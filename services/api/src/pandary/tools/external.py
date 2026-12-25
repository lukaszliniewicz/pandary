import time
from dataclasses import dataclass
from typing import Any, cast

import httpx

from pandary.db.base import JsonObject, JsonValue
from pandary.http_safety import bounded_json
from pandary.tools.evidence import clean_external_text, injection_indicators


@dataclass(frozen=True, slots=True)
class ToolConnectionConfig:
    adapter_type: str
    endpoint: str | None
    credentials: dict[str, Any]
    options: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolConnectionTestResult:
    success: bool
    detail: str
    latency_ms: int
    status_code: int | None = None


@dataclass(frozen=True, slots=True)
class ExternalToolResponse:
    result: JsonValue
    usage: JsonObject


def _bearer(config: ToolConnectionConfig) -> dict[str, str]:
    api_key = config.credentials.get("api_key") or config.credentials.get("google_books_api_key")
    if not isinstance(api_key, str):
        return {}
    api_key = api_key.strip()
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


async def test_tool_connection(
    client: httpx.AsyncClient,
    config: ToolConnectionConfig,
) -> ToolConnectionTestResult:
    started = time.monotonic()
    responses: list[httpx.Response] = []
    try:
        if config.adapter_type in {"jina_search_reader", "jina_search"}:
            responses.append(
                await client.post(
                    (config.endpoint or "https://s.jina.ai").rstrip("/") + "/",
                    headers={"Accept": "application/json", **_bearer(config)},
                    json={"q": "Pandary connectivity test", "count": 3, "respondWith": "json"},
                )
            )
        elif config.adapter_type == "google_books":
            api_key = config.credentials.get("google_books_api_key") or config.credentials.get(
                "api_key"
            )
            params: dict[str, str | int] = {"q": "intitle:Pandary", "maxResults": 1}
            if isinstance(api_key, str) and api_key:
                params["key"] = api_key
            responses.append(
                await client.get(
                    config.endpoint or "https://www.googleapis.com/books/v1/volumes",
                    params=params,
                )
            )
        elif config.adapter_type == "open_library":
            contact = config.options.get("contact")
            if not isinstance(contact, str) or not contact.strip():
                return ToolConnectionTestResult(
                    success=False,
                    detail="Open Library requires a contact email or URL.",
                    latency_ms=0,
                )
            responses.append(
                await client.get(
                    config.endpoint or "https://openlibrary.org/search.json",
                    params={"title": "Pandary", "limit": 1},
                    headers={"User-Agent": f"Pandary/0.1 (+{contact.strip()})"},
                )
            )
        elif config.adapter_type == "book_catalogues":
            api_key = config.credentials.get("google_books_api_key") or config.credentials.get(
                "api_key"
            )
            contact = config.options.get("contact")
            if isinstance(api_key, str) and api_key:
                responses.append(
                    await client.get(
                        "https://www.googleapis.com/books/v1/volumes",
                        params={"q": "intitle:Pandary", "maxResults": 1, "key": api_key},
                    )
                )
            if isinstance(contact, str) and contact.strip():
                responses.append(
                    await client.get(
                        "https://openlibrary.org/search.json",
                        params={"title": "Pandary", "limit": 1},
                        headers={"User-Agent": f"Pandary/0.1 (+{contact.strip()})"},
                    )
                )
            if not responses:
                return ToolConnectionTestResult(
                    success=False,
                    detail="Combined book catalogues require at least one configured source.",
                    latency_ms=0,
                )
        else:
            return ToolConnectionTestResult(
                success=False,
                detail=f"Unsupported tool adapter: {config.adapter_type}",
                latency_ms=0,
            )
        for response in responses:
            response.raise_for_status()
    except httpx.HTTPStatusError as error:
        return ToolConnectionTestResult(
            success=False,
            detail=f"The tool provider returned HTTP {error.response.status_code}.",
            latency_ms=round((time.monotonic() - started) * 1000),
            status_code=error.response.status_code,
        )
    except httpx.HTTPError as error:
        return ToolConnectionTestResult(
            success=False,
            detail=f"Tool connection failed: {type(error).__name__}",
            latency_ms=round((time.monotonic() - started) * 1000),
        )
    return ToolConnectionTestResult(
        success=True,
        detail="The tool provider responded successfully.",
        latency_ms=round((time.monotonic() - started) * 1000),
        status_code=responses[-1].status_code,
    )


async def jina_search(
    client: httpx.AsyncClient,
    config: ToolConnectionConfig,
    *,
    query: str,
    limit: int,
) -> ExternalToolResponse:
    response = await client.post(
        (config.endpoint or "https://s.jina.ai").rstrip("/") + "/",
        headers={"Accept": "application/json", **_bearer(config)},
        json={"q": query, "count": max(3, min(limit, 10)), "respondWith": "json"},
    )
    response.raise_for_status()
    payload = bounded_json(response, maximum_bytes=2_000_000)
    items = _search_items(payload)
    results: list[JsonObject] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = clean_external_text(item.get("url"), maximum_characters=2048)
        if url is None:
            continue
        title = clean_external_text(
            item.get("title"), maximum_characters=500, collapse_whitespace=True
        )
        snippet = clean_external_text(
            item.get("description") or item.get("snippet") or item.get("content"),
            maximum_characters=2_000,
            collapse_whitespace=True,
        )
        flags = injection_indicators(value for value in (title, snippet) if value is not None)
        results.append(
            {
                "title": title,
                "url": url,
                "snippet": snippet,
                "safety_flags": flags,
            }
        )
        if len(results) >= limit:
            break
    return ExternalToolResponse(
        result={"results": results},
        usage=_response_usage(response, payload),
    )


async def jina_read(
    client: httpx.AsyncClient,
    config: ToolConnectionConfig,
    *,
    url: str,
    max_characters: int,
) -> ExternalToolResponse:
    endpoint = config.options.get("reader_endpoint", "https://r.jina.ai")
    if not isinstance(endpoint, str):
        endpoint = "https://r.jina.ai"
    response = await client.post(
        endpoint.rstrip("/") + "/",
        headers={"Accept": "application/json", **_bearer(config)},
        json={"url": url, "respondWith": "json", "tokenBudget": max_characters // 3},
    )
    response.raise_for_status()
    payload = bounded_json(response, maximum_bytes=2_000_000)
    data = payload.get("data") if isinstance(payload, dict) else None
    if isinstance(data, dict):
        title_value = data.get("title")
        content_value = data.get("content")
        published_value = data.get("publishedTime") or data.get("published_at")
    else:
        title_value = None
        content_value = data
        published_value = None
    title = clean_external_text(
        title_value,
        maximum_characters=500,
        collapse_whitespace=True,
    )
    content = clean_external_text(content_value, maximum_characters=max_characters)
    published_at = clean_external_text(
        published_value,
        maximum_characters=128,
        collapse_whitespace=True,
    )
    flags = injection_indicators(value for value in (title, content) if value is not None)
    return ExternalToolResponse(
        result={
            "document": {
                "title": title,
                "url": url,
                "content": content,
                "published_at": published_at,
                "safety_flags": flags,
            }
        },
        usage=_response_usage(response, payload),
    )


def _search_items(payload: object) -> list[Any]:
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        return cast(list[Any], data["results"])
    if isinstance(data, list):
        return data
    results = payload.get("results")
    return results if isinstance(results, list) else []


def _response_usage(response: httpx.Response, payload: object) -> JsonObject:
    usage: JsonObject = {"status_code": response.status_code}
    if isinstance(payload, dict) and isinstance(payload.get("usage"), dict):
        for key, value in list(payload["usage"].items())[:32]:
            if isinstance(key, str) and isinstance(value, (str, int, float, bool)):
                usage[key[:80]] = value[:512] if isinstance(value, str) else value
    for header in (
        "x-ratelimit-limit-requests",
        "x-ratelimit-remaining-requests",
        "x-ratelimit-limit-tokens",
        "x-ratelimit-remaining-tokens",
        "retry-after",
    ):
        value = response.headers.get(header)
        if value is not None:
            usage[header.replace("-", "_")] = value[:80]
    return usage
