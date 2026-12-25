from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select, text

from pandary.ai.provider_probe import ProviderProbeConfig
from pandary.config import Settings
from pandary.db.base import JsonObject
from pandary.db.models import ModelEndpoint, ProviderConnection
from pandary.db.session import create_engine, create_session_factory
from pandary.secret_vault import credential_envelope_version, decrypt_connection_credentials


@dataclass(frozen=True, slots=True)
class ConfiguredGenerationEndpoint:
    provider_id: uuid.UUID
    endpoint_id: uuid.UUID
    provider_type: str
    provider_display_name: str
    provider_model_id: str
    endpoint_display_alias: str
    endpoint_revision: int
    endpoint_version: int
    endpoint_lifecycle_state: str
    api_dialect: str
    config: ProviderProbeConfig
    pricing: JsonObject
    reasoning_mapping: JsonObject
    default_parameters: JsonObject


async def load_configured_generation_endpoint(
    settings: Settings,
    *,
    provider_id: uuid.UUID,
    endpoint_id: uuid.UUID,
) -> ConfiguredGenerationEndpoint:
    engine = create_engine(settings)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            connection = await session.scalar(
                select(ProviderConnection).where(ProviderConnection.id == provider_id)
            )
            endpoint = await session.scalar(
                select(ModelEndpoint).where(ModelEndpoint.id == endpoint_id)
            )
            if connection is None:
                raise ValueError(f"Provider connection {provider_id} was not found")
            if endpoint is None:
                raise ValueError(f"Model endpoint {endpoint_id} was not found")
            if endpoint.connection_id != connection.id:
                raise ValueError("The endpoint does not belong to the selected provider")
            credentials: dict[str, Any] = {}
            if connection.credential_ciphertext is not None:
                credentials = decrypt_connection_credentials(
                    connection.credential_ciphertext,
                    settings=settings,
                    workspace_id=connection.workspace_id,
                    record_id=connection.id,
                    record_type="provider_connection",
                    envelope_version=credential_envelope_version(connection),
                    key_id=connection.credential_key_id,
                )
            config = ProviderProbeConfig(
                provider_type=connection.provider_type,
                base_url=connection.base_url,
                project=connection.project,
                location=connection.location,
                auth_strategy=connection.auth_strategy,
                credentials=credentials,
                timeout_seconds=connection.timeout_seconds,
                transport_settings=connection.transport_settings,
            )
            return ConfiguredGenerationEndpoint(
                provider_id=connection.id,
                endpoint_id=endpoint.id,
                provider_type=connection.provider_type,
                provider_display_name=connection.display_name,
                provider_model_id=endpoint.provider_model_id,
                endpoint_display_alias=endpoint.display_alias,
                endpoint_revision=endpoint.revision,
                endpoint_version=endpoint.version,
                endpoint_lifecycle_state=endpoint.lifecycle_state,
                api_dialect=endpoint.api_dialect,
                config=config,
                pricing=dict(endpoint.pricing),
                reasoning_mapping=dict(endpoint.reasoning_mapping),
                default_parameters=dict(endpoint.default_parameters),
            )
    finally:
        await engine.dispose()
