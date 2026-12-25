import uuid

import httpx
import pytest
from pydantic import AnyHttpUrl

from pandary import __version__
from pandary.config import Settings
from pandary.main import create_app


@pytest.mark.asyncio
async def test_health_and_metadata_contracts() -> None:
    app = create_app(Settings(environment="test"))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/api/v1/health")
        metadata = await client.get("/api/v1/meta")

    assert health.status_code == 200
    assert health.json() == {
        "status": "ok",
        "service": "pandary-api",
        "version": __version__,
    }
    assert metadata.status_code == 200
    assert metadata.json()["name"] == "Pandary"
    assert metadata.json()["service"] == "pandary-api"
    assert metadata.json()["version"] == __version__
    assert metadata.json()["api_version"] == "v1"
    assert metadata.json()["python_target"] == "3.14"
    assert uuid.UUID(metadata.json()["instance_id"]).version == 4
    assert metadata.json()["discovery_protocol"] == 2


@pytest.mark.asyncio
async def test_tool_catalogue_is_read_only_and_provider_neutral() -> None:
    app = create_app(Settings(environment="test"))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/tools")

    assert response.status_code == 200
    tools = {tool["name"]: tool for tool in response.json()["tools"]}
    assert set(tools) == {"books.lookup", "web.search", "web.read"}
    assert all(tool["mutates_catalogue"] is False for tool in tools.values())
    assert "jina" not in str(response.json()).casefold()


def test_cookie_security_follows_the_configured_production_origin() -> None:
    assert Settings(
        environment="production", web_origin=AnyHttpUrl("https://pandary.example.test")
    ).secure_cookies
    assert not Settings(
        environment="production", web_origin=AnyHttpUrl("http://pandary.home:8080")
    ).secure_cookies
