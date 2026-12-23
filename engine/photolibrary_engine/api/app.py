"""FastAPI application factory, session bootstrap, static UI serving, and lifespan."""

from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..ai.biometric_store import BiometricStore
from ..ai.faces import FaceAnalyzer
from ..ai.hybrid_search import HybridSearchEngine
from ..ai.ocr import LocalOcrEngine
from ..ai.siglip2 import SIGLIP2_EMBED_DIM, Siglip2Embedder
from ..ai.vector_store import VectorStore
from ..ai.video_vector_store import VideoKeyframeVectorStore
from ..auth import SESSION_COOKIE_NAME, verify_bearer_token
from ..config import EngineRuntimeConfig, SettingsStore
from ..db import CatalogRepository, DatabaseManager, run_migrations
from ..events import EventHub
from ..jobs import AiJobManager, SyncManager
from ..logging_setup import configure_logging
from ..maintenance import maybe_create_daily_backup
from .routes import router


def create_app(
    config: EngineRuntimeConfig,
    *,
    on_ready: Callable[[], None] | None = None,
    shutdown_callback: Callable[[], None] | None = None,
) -> FastAPI:
    """Create a configured loopback FastAPI instance with managed lifecycle."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        config.ensure_app_data_directories()
        logger = configure_logging(config.logs_dir)
        logger.info("Initializing PhotoLibrary engine v%s (pid=%s)", __version__, os.getpid())

        db_manager = DatabaseManager(config.database_path)
        with db_manager.connection() as conn:
            schema_version = run_migrations(conn)
        logger.info(
            "SQLite catalog ready at %s (schema_version=%d)",
            config.database_path,
            schema_version,
        )

        settings_store = SettingsStore(config.settings_path)
        settings = settings_store.load()
        event_hub = EventHub()
        repository = CatalogRepository(db_manager)
        sync_manager = SyncManager(
            db=db_manager,
            thumbnails_dir=config.thumbnails_dir,
            event_hub=event_hub,
        )
        vector_store = VectorStore(
            db=db_manager,
            index_path=config.vectors_dir / "image_embeddings.usearch",
            ndim=SIGLIP2_EMBED_DIM,
        )
        video_vector_store = VideoKeyframeVectorStore(
            db=db_manager,
            index_path=config.vectors_dir / "video_keyframe_embeddings.usearch",
            ndim=SIGLIP2_EMBED_DIM,
        )
        biometric_store = BiometricStore(config.biometrics_dir)
        siglip_embedder = Siglip2Embedder(
            config.models_dir,
            max_cpu_threads=settings.max_worker_threads,
        )
        ocr_engine = LocalOcrEngine(max_cpu_threads=settings.max_worker_threads)
        face_analyzer = FaceAnalyzer(
            config.models_dir,
            max_cpu_threads=settings.max_worker_threads,
        )
        hybrid_search = HybridSearchEngine(
            db=db_manager,
            vector_store=vector_store,
            video_vector_store=video_vector_store,
            embedder=siglip_embedder,
        )
        ai_manager = AiJobManager(
            db=db_manager,
            repository=repository,
            thumbnails_dir=config.thumbnails_dir,
            video_previews_dir=config.video_previews_dir,
            face_crops_dir=config.face_crops_dir,
            vector_store=vector_store,
            video_vector_store=video_vector_store,
            biometric_store=biometric_store,
            embedder=siglip_embedder,
            ocr_engine=ocr_engine,
            face_analyzer=face_analyzer,
            event_hub=event_hub,
            get_settings=lambda: app.state.settings,
        )

        app.state.config = config
        app.state.logger = logger
        app.state.db = db_manager
        app.state.repository = repository
        app.state.sync_manager = sync_manager
        app.state.vector_store = vector_store
        app.state.video_vector_store = video_vector_store
        app.state.biometric_store = biometric_store
        app.state.siglip_embedder = siglip_embedder
        app.state.ocr_engine = ocr_engine
        app.state.face_analyzer = face_analyzer
        app.state.hybrid_search = hybrid_search
        app.state.ai_manager = ai_manager
        app.state.settings_store = settings_store
        app.state.settings = settings
        app.state.event_hub = event_hub
        app.state.started_at = time.monotonic()
        app.state.shutdown_callback = shutdown_callback
        app.state.bootstrap_consumed = False

        stop_heartbeat = asyncio.Event()

        async def _heartbeat_loop() -> None:
            while not stop_heartbeat.is_set():
                try:
                    await asyncio.wait_for(
                        stop_heartbeat.wait(),
                        timeout=config.heartbeat_interval_seconds,
                    )
                except TimeoutError:
                    if event_hub.client_count > 0:
                        await event_hub.publish(
                            "engine.heartbeat",
                            {
                                "pid": os.getpid(),
                                "uptime_seconds": round(time.monotonic() - app.state.started_at, 3),
                            },
                        )

        heartbeat_task = asyncio.create_task(_heartbeat_loop())

        # Trigger lightweight non-blocking daily backup check if catalog is populated
        async def _auto_daily_backup() -> None:
            try:
                snap = await asyncio.to_thread(
                    maybe_create_daily_backup,
                    db_manager,
                    config.backups_dir,
                )
                if snap is not None:
                    logger.info(
                        "Automatic daily backup created: %s (%d bytes)",
                        snap.filename,
                        snap.size_bytes,
                    )
            except Exception as exc:
                logger.warning("Automatic daily backup skipped: %s", exc)

        backup_task = asyncio.create_task(_auto_daily_backup())

        if on_ready is not None:
            on_ready()

        try:
            yield
        finally:
            stop_heartbeat.set()
            heartbeat_task.cancel()
            backup_task.cancel()
            for task in (heartbeat_task, backup_task):
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await ai_manager.shutdown()
            await sync_manager.shutdown()
            db_manager.checkpoint_and_close()
            logger.info("PhotoLibrary engine shut down cleanly.")

    app = FastAPI(
        title="PhotoLibrary Local Engine",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    if config.dev_cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=config.dev_cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.get("/auth/bootstrap", include_in_schema=False)
    def bootstrap_desktop_session(
        request: Request,
        code: str = Query(default=""),
    ) -> RedirectResponse:
        """Exchange the one-time launch code for an HttpOnly loopback session cookie."""
        existing_cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if verify_bearer_token(config.session_token, existing_cookie):
            return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)

        if request.app.state.bootstrap_consumed or not verify_bearer_token(
            config.bootstrap_code, code
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or already-used desktop bootstrap code.",
            )

        request.app.state.bootstrap_consumed = True
        response = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=config.session_token,
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    app.include_router(router)

    web_dist = config.web_dist_dir
    if web_dist is not None and (web_dist / "index.html").is_file():
        assets_dir = web_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        index_html = (web_dist / "index.html").resolve()
        dist_root = web_dist.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path.startswith("api/") or full_path.startswith("auth/"):
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
            if full_path:
                candidate = (dist_root / full_path).resolve()
                if (
                    candidate.is_file()
                    and (candidate == dist_root or dist_root in candidate.parents)
                ):
                    return FileResponse(candidate)
            return FileResponse(index_html)

    return app
