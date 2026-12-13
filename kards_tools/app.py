from __future__ import annotations

from pathlib import Path
import asyncio
from contextlib import asynccontextmanager, suppress
from . import console, __version__

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .routes import router

PROJECT_ROOT = Path(__file__).resolve().parent.parent
WEB_DIST_DIR = PROJECT_ROOT / "web" / "dist"


@asynccontextmanager
async def lifespan(app):
    console.initialize()
    task = asyncio.create_task(console.scheduler())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def create_app() -> FastAPI:
    app = FastAPI(title="KARDS 账号管理工具", version=__version__, lifespan=lifespan)
    app.include_router(console.router)
    app.include_router(router)

    @app.get("/api/version")
    def version():
        return {"version": __version__}

    if WEB_DIST_DIR.exists():
        assets_dir = WEB_DIST_DIR / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            if full_path.startswith("api"):
                raise HTTPException(status_code=404, detail="Not Found")
            candidate = (WEB_DIST_DIR / full_path).resolve()
            if full_path not in ("","index.html") and candidate.is_file() and candidate.is_relative_to(WEB_DIST_DIR.resolve()):
                return FileResponse(candidate)
            return FileResponse(WEB_DIST_DIR / "index.html", headers={"Cache-Control": "no-store"})

    return app


app = create_app()
