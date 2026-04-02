from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from fastapi import WebSocket
from sqlalchemy import desc, select

from app.core.database import SessionLocal
from app.models import Camera, EventLog


class WebSocketHub:
    def __init__(self) -> None:
        self.connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self.connections.add(websocket)

    async def disconnect(self, websocket: WebSocket) -> None:
        async with self._lock:
            self.connections.discard(websocket)

    async def broadcast(self, data: dict[str, Any]) -> None:
        async with self._lock:
            stale: list[WebSocket] = []
            for websocket in self.connections:
                try:
                    await websocket.send_json(data)
                except Exception:
                    stale.append(websocket)
            for websocket in stale:
                self.connections.discard(websocket)


class EventService:
    def __init__(self) -> None:
        self.hub = WebSocketHub()
        self.loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def _schedule_emit(self, kind: str, payload: dict[str, Any]) -> None:
        if self.loop is None:
            return
        asyncio.run_coroutine_threadsafe(
            self.hub.broadcast({"kind": kind, "payload": payload}),
            self.loop,
        )

    def emit_camera_state(self, payload: dict[str, Any]) -> None:
        self._schedule_emit("camera_state", payload)

    def log(
        self,
        *,
        camera_id: int | None,
        level: str,
        event_type: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with SessionLocal() as db:
            event = EventLog(
                camera_id=camera_id,
                level=level,
                event_type=event_type,
                message=message,
                details=json.dumps(details, ensure_ascii=False) if details else None,
            )
            db.add(event)
            db.commit()
            db.refresh(event)

            payload = serialize_log(event)
            if camera_id:
                camera = db.get(Camera, camera_id)
                if camera:
                    payload["camera_name"] = camera.name

        self._schedule_emit("log", payload)
        return payload

    def recent_logs(self, limit: int = 25) -> list[dict[str, Any]]:
        with SessionLocal() as db:
            stmt = select(EventLog).order_by(desc(EventLog.created_at), desc(EventLog.id)).limit(limit)
            return [serialize_log(item) for item in db.scalars(stmt)]


def serialize_log(event: EventLog) -> dict[str, Any]:
    details = {}
    if event.details:
        try:
            details = json.loads(event.details)
        except json.JSONDecodeError:
            details = {"raw": event.details}

    return {
        "id": event.id,
        "camera_id": event.camera_id,
        "level": event.level,
        "event_type": event.event_type,
        "message": event.message,
        "details": details,
        "created_at": _format_datetime(event.created_at),
    }


def _format_datetime(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.strftime("%Y-%m-%d %H:%M:%S")
