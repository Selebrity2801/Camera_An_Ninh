from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app import models
from app.core.config import settings
from app.core.database import Base, engine
from app.routers.web import router as web_router
from app.services.camera import CameraManager
from app.services.email import EmailService
from app.services.events import EventService
from app.services.recognition import FaceRecognitionService


def init_db() -> None:
    Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()

    recognition_service = FaceRecognitionService()
    email_service = EmailService()
    event_service = EventService()
    event_service.set_loop(asyncio.get_running_loop())
    camera_manager = CameraManager(recognition_service, event_service)

    app.state.recognition_service = recognition_service
    app.state.email_service = email_service
    app.state.event_service = event_service
    app.state.camera_manager = camera_manager

    recognition_service.train_model()
    camera_manager.sync_from_db()
    event_service.log(
        camera_id=None,
        level="info",
        event_type="system_ready",
        message="SecureVision da san sang.",
    )
    yield
    camera_manager.stop_all()


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, same_site="lax")
app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")
app.include_router(web_router)
