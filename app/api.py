from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_oauth2_redirect_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.core.deployment_config import load_deployment_config_from_env
from app.karak_router_bundle import build_karak_router_bundle, create_karak_service_container
from app.runtime import RevisionConflict
from app.version import get_package_version

OPENAPI_TAGS = [
    {
        "name": "Karak - frontend",
        "description": "HTML pages for phase-based frontend entry points.",
    },
    {
        "name": "Karak - bootstrap",
        "description": "Startup/session bootstrap before lobby and gameplay.",
    },
    {
        "name": "Karak - lobby",
        "description": "Lobby and pre-game setup endpoints. Placeholder for now.",
    },
    {
        "name": "Karak - game sessions",
        "description": "Runtime creation, joining, and safe participant projections.",
    },
    {
        "name": "Karak - game",
        "description": "Phase 3 gameplay endpoints.",
    },
    {
        "name": "Karak - results",
        "description": "Final game results and restart endpoints.",
    },
    {
        "name": "Karak - ops & diagnostics",
        "description": "Operative tools.",
    },
]

APP_DESCRIPTION = """
Karak is a browser game and API integration package.

- Browser pages are served by the same FastAPI app as the game API.
- Game, lobby, bootstrap, results, and diagnostics endpoints are grouped under separate routers.
- Authentication is handled through the configured application auth flow where deployment requires it.

**Useful links**
- Full server bootstrap: `GET /` or `GET /server`
- Client-only join page: `GET /join`
- Legacy Phase 1 bootstrap: `GET /phase1`
- Phase 2 lobby: `GET /phase2`
- Phase 5 character editor: `GET /phase5`
- Phase 3 game: `GET /phase3`
- Phase 4 results: `GET /phase4`
- Proving grounds (server machine only): `GET /phase9`
- Swagger UI: `GET /api/docs`
- ReDoc: `GET /api/redoc`
- OpenAPI JSON: `GET /api/openapi.json`
""".strip()

PACKAGE_ROOT = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_ROOT / "static"


def normalize_public_base_path(path: str) -> str:
    if not path:
        return ""
    normalized = path.strip()
    if not normalized or normalized == "/":
        return ""
    return "/" + normalized.strip("/")


def get_optional_local_dev_jwt() -> str:
    if (os.getenv("AUTH_JWT_ALGORITHM") or "").strip().upper() != "HS256":
        return ""
    try:
        from app.core.local_dev_auth import ensure_local_dev_jwt
    except ImportError:
        return ""
    return ensure_local_dev_jwt()


def create_karak_app(*, frontend_public_base_path: str = "") -> FastAPI:
    deployment_config = load_deployment_config_from_env()
    services = create_karak_service_container()
    public_base_path = normalize_public_base_path(frontend_public_base_path or deployment_config.public_base_path)

    karak_app = FastAPI(
        title="Karak / Sandbox - API",
        version=get_package_version(),
        description=APP_DESCRIPTION,
        docs_url=None,
        redoc_url="/api/redoc",
        openapi_url="/api/openapi.json",
        swagger_ui_parameters={
            "docExpansion": "list",
            "defaultModelsExpandDepth": -1,
            "displayRequestDuration": True,
        },
        openapi_tags=OPENAPI_TAGS,
    )

    karak_app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @karak_app.exception_handler(RevisionConflict)
    async def revision_conflict_handler(_, exc: RevisionConflict) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "detail": exc.detail["message"],
                "current_revision": exc.current_revision,
            },
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield

    karak_app.router.lifespan_context = lifespan

    @karak_app.get("/api/docs", include_in_schema=False)
    def swagger_ui_html() -> HTMLResponse:
        local_dev_jwt = get_optional_local_dev_jwt()
        local_dev_jwt_json = json.dumps(local_dev_jwt)
        openapi_url = f"{public_base_path}{karak_app.openapi_url}" if public_base_path else karak_app.openapi_url
        openapi_url_json = json.dumps(openapi_url)
        title_json = json.dumps(f"{karak_app.title} - Swagger UI")
        oauth2_redirect_url = f"{public_base_path}/api/docs/oauth2-redirect" if public_base_path else "/api/docs/oauth2-redirect"
        oauth2_redirect_url_json = json.dumps(oauth2_redirect_url)

        return HTMLResponse(
            f"""
            <!DOCTYPE html>
            <html>
            <head>
                <link type="text/css" rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui.css">
                <link rel="shortcut icon" href="https://fastapi.tiangolo.com/img/favicon.png">
                <title>{karak_app.title} - Swagger UI</title>
            </head>
            <body>
                <div id="swagger-ui"></div>
                <script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"></script>
                <script>
                    const karakLocalDevJwt = {local_dev_jwt_json};
                    const ui = SwaggerUIBundle({{
                        url: {openapi_url_json},
                        dom_id: "#swagger-ui",
                        layout: "BaseLayout",
                        deepLinking: true,
                        showExtensions: true,
                        showCommonExtensions: true,
                        docExpansion: "list",
                        defaultModelsExpandDepth: -1,
                        displayRequestDuration: true,
                        oauth2RedirectUrl: window.location.origin + {oauth2_redirect_url_json},
                        requestInterceptor: function(request) {{
                            request.headers = request.headers || {{}};
                            if (karakLocalDevJwt && !request.headers.Authorization) {{
                                request.headers.Authorization = "Bearer " + karakLocalDevJwt;
                            }}
                            return request;
                        }},
                    }});
                    window.ui = ui;
                    document.title = {title_json};
                </script>
            </body>
            </html>
            """
        )

    @karak_app.get("/api/docs/oauth2-redirect", include_in_schema=False)
    def swagger_ui_redirect() -> HTMLResponse:
        return get_swagger_ui_oauth2_redirect_html()

    karak_app.include_router(
        build_karak_router_bundle(
            services=services,
            ops_app=karak_app,
            frontend_public_base_path=public_base_path,
            frontend_advertised_origin=deployment_config.advertised_origin,
            frontend_deployment_mode=deployment_config.mode.value,
            frontend_include_shmc_auth=deployment_config.shmc_browser_auth_enabled,
            frontend_server_host=deployment_config.host,
            frontend_server_port=deployment_config.port,
        )
    )

    return karak_app


app = create_karak_app()
