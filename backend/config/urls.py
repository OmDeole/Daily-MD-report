"""
Standalone URL configuration.
- /admin/  -> Django Admin (Groups, Permissions, InputFileUpload audit & rollback)
- /api/    -> Exact API contract expected by the unchanged React frontend
- /*       -> Serves built React SPA from ../dist/ if built (handy for local testing;
              in production IIS serves the frontend and ARR proxies /api/* to Django)
"""
from __future__ import annotations

from pathlib import Path
from django.conf import settings
from django.contrib import admin
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.urls import include, path, re_path

FRONTEND_DIST = Path(settings.PROJECT_ROOT) / "dist"


def serve_spa_or_asset(request: HttpRequest, asset_path: str = "") -> HttpResponse:
    if not FRONTEND_DIST.exists():
        return HttpResponse(
            "Django MIS Backend is running. Build frontend (`npm run build`) or run Vite dev server.",
            content_type="text/plain",
        )
    cleaned = asset_path.lstrip("/")
    if cleaned:
        candidate = (FRONTEND_DIST / cleaned).resolve()
        if str(candidate).startswith(str(FRONTEND_DIST.resolve())) and candidate.is_file():
            return FileResponse(open(candidate, "rb"))
    index_file = FRONTEND_DIST / "index.html"
    if index_file.is_file():
        return FileResponse(open(index_file, "rb"), content_type="text/html")
    raise Http404("Frontend build index.html not found")


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", include("executive_mis.urls")),
    re_path(r"^(?P<asset_path>.*)$", serve_spa_or_asset),
]
