import asyncio
import os
from contextlib import asynccontextmanager, suppress
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError

from .admin import router as admin_router
from .config import ROOT, database_url
from .conversation import load_catalogue, router as conversation_router
from .database import all_schemes, find_scheme, initialize_catalogue, open_database
from .eligibility import Assessment, AssessmentRequest, assess
from .monitoring import SOURCES, monitor_daily, recent_changes
from .translation import warm_inbound_translation, warm_translation
from .voice import router as voice_router


def create_app(db_url: str | None = None, *, monitor_sources: bool = False, prepare_voice: bool = False) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = open_database(db_url or database_url())
        preparation = None
        monitor = None
        try:
            initialize_catalogue(engine)
            app.state.database = engine
            if prepare_voice:
                await asyncio.to_thread(warm_inbound_translation, installed_only=True)
                preparation = asyncio.gather(
                    load_catalogue(engine), asyncio.to_thread(warm_translation),
                    asyncio.to_thread(warm_inbound_translation), return_exceptions=True,
                )
            if monitor_sources:
                monitor = asyncio.create_task(monitor_daily(engine))
            yield
        finally:
            if preparation is not None:
                preparation.cancel()
                with suppress(asyncio.CancelledError):
                    await preparation
            if monitor is not None:
                monitor.cancel()
                with suppress(asyncio.CancelledError):
                    await monitor
            engine.dispose()

    app = FastAPI(title="Yojana Mitra", lifespan=lifespan)
    frontend = ROOT / "frontend"
    app.mount("/static", StaticFiles(directory=frontend), name="static")
    app.include_router(voice_router)
    app.include_router(conversation_router)
    app.include_router(admin_router)

    @app.get("/", include_in_schema=False)
    def home():
        voice_configured = bool(os.getenv("MURF_API_KEY", "").strip())
        html = (frontend / "phone.html").read_text(encoding="utf-8")
        html = html.replace("{{ voice_configured }}", "true" if voice_configured else "false")
        html = html.replace(
            "{{ voice_status }}",
            "Ready to call" if voice_configured else "Voice unavailable. Murf API key is not set.",
        )
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/schemes", include_in_schema=False)
    def scheme_browser():
        return FileResponse(frontend / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/health")
    def health(request: Request):
        try:
            database = request.app.state.database
            count = len(all_schemes(database))
        except SQLAlchemyError:
            raise HTTPException(503, "The catalogue database is unavailable.") from None
        return {"status": "ok", "database": database.dialect.name, "schemes": count}

    @app.get("/api/schemes")
    def search(
        request: Request,
        response: Response,
        q: str = Query(default="", max_length=120),
        scope: Literal["all", "central", "telangana"] = "all",
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=50, ge=1, le=100),
    ):
        tokens = q.casefold().split()
        matches = []
        try:
            for scheme in all_schemes(request.app.state.database):
                if scope == "central" and scheme["level"] != "Central":
                    continue
                if scope == "telangana" and scheme["coverage"] != "Telangana":
                    continue
                terms = [
                    scheme["title"], scheme["short_name"], scheme["category"],
                    scheme["coverage"], scheme["summary"], scheme["slug"], *scheme["tags"],
                ]
                index = " ".join(terms).casefold()
                if all(token in index for token in tokens):
                    matches.append(scheme)
        except SQLAlchemyError:
            raise HTTPException(503, "The catalogue database is unavailable.") from None
        response.headers["X-Total-Count"] = str(len(matches))
        return matches[offset:offset + limit]

    def lookup(request: Request, slug: str) -> dict:
        try:
            scheme = find_scheme(request.app.state.database, slug)
        except SQLAlchemyError:
            raise HTTPException(503, "The catalogue database is unavailable.") from None
        if scheme is None:
            raise HTTPException(404, "Scheme not found.")
        return scheme

    @app.get("/api/schemes/{slug}")
    def get_scheme(request: Request, slug: str):
        return lookup(request, slug)

    @app.post("/api/eligibility/check", response_model=Assessment)
    def eligibility(request: Request, body: AssessmentRequest):
        return assess(lookup(request, body.slug), body.answers)

    @app.get("/api/updates")
    def updates(request: Request):
        try:
            changes = recent_changes(request.app.state.database, "confirmed")
        except SQLAlchemyError:
            raise HTTPException(503, "Source updates are unavailable.") from None
        return [
            {
                "slug": item["slug"],
                "detected_at": item["detected_at"],
                "summary": item["review_note"],
                "official_url": SOURCES[item["slug"]],
            }
            for item in changes
        ]

    return app


app = create_app(
    monitor_sources=os.getenv("MONITOR_SOURCES", "1") == "1",
    prepare_voice=bool(os.getenv("MURF_API_KEY", "").strip()),
)
