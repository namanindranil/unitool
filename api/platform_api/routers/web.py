"""The built React app: static assets and the single-page-app fallback. Registered last."""
from __future__ import annotations

from fastapi import APIRouter, FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from platform_api.config import Settings


def mount(app: FastAPI, s: Settings) -> None:
    if (s.web_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=s.web_dist / "assets"), name="assets")
    router = APIRouter(include_in_schema=False)

    @router.get("/{path:path}")
    def spa(path: str):
        if path.startswith(("api/", "auth/", "internal/")):
            return JSONResponse({"detail": "Not found"}, status_code=404)
        top = (s.web_dist / path).resolve()
        # Root files from web/public (favicon and the like), never anything outside the build folder.
        if path and "/" not in path and top.is_file() and top.parent == s.web_dist.resolve():
            return FileResponse(top)
        index = s.web_dist / "index.html"
        if not index.is_file():
            return JSONResponse({"detail": "Web app not built. Run: cd web && npm install && npm run build"},
                                status_code=503)
        return FileResponse(index)

    app.include_router(router)
