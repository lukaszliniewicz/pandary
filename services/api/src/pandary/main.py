import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.routing import Route

from pandary import __version__
from pandary.api.capacity import install_capacity_handler
from pandary.api.integrity import install_integrity_handler
from pandary.api.router import router
from pandary.config import Settings, get_settings
from pandary.db.session import create_engine, create_session_factory
from pandary.discovery import (
    DiscoveryAdvertiser,
    DiscoveryConfiguration,
    load_instance_id,
)
from pandary.mail import shutdown_mail_executor
from pandary.mcp_http import MCPHttpEndpoint
from pandary.net.guarded import outgoing_async_client
from pandary.notifications.webhook import NOTIFICATION_TIMEOUT_SECONDS
from pandary.observability import (
    OperationalLogBuffer,
    OperationalLoggingMiddleware,
    quiet_http_client_logging,
)
from pandary.texts import install_translated_errors


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    quiet_http_client_logging()
    initial_instance_id = (
        load_instance_id(resolved_settings) if resolved_settings.environment == "test" else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as resources:
            resources.push_async_callback(app.state.mcp_http_endpoint.http_client.aclose)
            resources.callback(shutdown_mail_executor)
            security_errors = resolved_settings.security_configuration_errors()
            if resolved_settings.environment == "production" and security_errors:
                raise RuntimeError(
                    "Invalid Pandary production security configuration: "
                    + "; ".join(security_errors)
                )
            engine = create_engine(resolved_settings)
            resources.push_async_callback(engine.dispose)
            app.state.settings = resolved_settings
            app.state.db_engine = engine
            app.state.session_factory = create_session_factory(engine)
            external_http = outgoing_async_client(
                timeout=httpx.Timeout(resolved_settings.external_request_timeout_seconds),
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": f"Pandary/{__version__}"},
            )
            resources.push_async_callback(external_http.aclose)
            app.state.external_http = external_http
            notification_http = outgoing_async_client(
                allowlist=resolved_settings.outgoing_private_allowlist,
                timeout=httpx.Timeout(NOTIFICATION_TIMEOUT_SECONDS),
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": f"Pandary/{__version__}"},
            )
            resources.push_async_callback(notification_http.aclose)
            app.state.notification_http = notification_http
            advertiser: DiscoveryAdvertiser | None = None
            async with app.state.mcp_http_endpoint.lifespan():
                try:
                    if app.state.instance_id is None:
                        app.state.instance_id = await asyncio.to_thread(
                            load_instance_id,
                            resolved_settings,
                        )
                    if resolved_settings.discovery_enabled:
                        discovery_configuration = await asyncio.to_thread(
                            DiscoveryConfiguration.from_settings,
                            resolved_settings,
                            app.state.instance_id,
                        )
                        advertiser = DiscoveryAdvertiser(discovery_configuration)
                        await advertiser.start()
                        app.state.discovery_advertiser = advertiser
                    yield
                finally:
                    try:
                        if advertiser is not None:
                            await advertiser.close()
                    finally:
                        app.state.discovery_advertiser = None

    application = FastAPI(
        title="Pandary API",
        summary="A directory for physical things.",
        version=__version__,
        docs_url="/api/docs",
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = resolved_settings
    application.state.instance_id = initial_instance_id
    application.state.discovery_advertiser = None
    application.state.mcp_http_endpoint = MCPHttpEndpoint(application, resolved_settings)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[str(resolved_settings.web_origin).rstrip("/")],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    operational_logs = OperationalLogBuffer(resolved_settings.operational_log_capacity)
    application.state.operational_logs = operational_logs
    application.add_middleware(OperationalLoggingMiddleware, buffer=operational_logs)
    install_integrity_handler(application)
    install_capacity_handler(application)
    install_translated_errors(application)
    application.include_router(router)
    application.router.routes.append(
        Route(
            "/api/v1/mcp",
            endpoint=application.state.mcp_http_endpoint,
            include_in_schema=False,
        )
    )
    return application


app = create_app()
