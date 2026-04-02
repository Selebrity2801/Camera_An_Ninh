from __future__ import annotations

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from sqlalchemy import select

from app.core.config import settings
from app.core.database import SessionLocal
from app.models import Camera
from app.services.events import EventService
from app.services.recognition import FaceRecognitionService


def parse_source(source: str) -> int | str:
    source = source.strip()
    return int(source) if source.isdigit() else source


class CameraWorker:
    def __init__(
        self,
        camera: Camera,
        recognition_service: FaceRecognitionService,
        event_service: EventService,
    ) -> None:
        self.camera_id = camera.id
        self.name = camera.name
        self.location = camera.location
        self.source = camera.source
        self.recognition_service = recognition_service
        self.event_service = event_service

        self.capture: cv2.VideoCapture | None = None
        self.writer: cv2.VideoWriter | None = None
        self.recording_path: Path | None = None
        self.recording = False
        self.status = camera.status or "idle"
        self.last_unknown_seen_at: float | None = None
        self.last_detection_results: list[dict[str, Any]] = []
        self.latest_frame: bytes | None = build_placeholder_frame(self.name, "Dang cho ket noi...")
        self.latest_frame_at: str | None = None

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self.run, daemon=True, name=f"camera-{camera.id}")
        self._frame_counter = 0
        self._last_presence_sync = 0.0

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=3)
        self._stop_recording()
        self._release_capture()
        self._update_status("offline")

    def get_frame(self) -> bytes | None:
        with self._lock:
            return self.latest_frame

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.camera_id,
            "name": self.name,
            "location": self.location,
            "source": self.source,
            "status": self.status,
            "recording": self.recording,
            "recording_path": str(self.recording_path) if self.recording_path else None,
            "last_frame_at": self.latest_frame_at,
        }

    def run(self) -> None:
        while not self._stop_event.is_set():
            if self.capture is None or not self.capture.isOpened():
                if not self._connect():
                    time.sleep(settings.camera_retry_seconds)
                    continue

            ok, frame = self.capture.read()
            if not ok or frame is None:
                self.event_service.log(
                    camera_id=self.camera_id,
                    level="warning",
                    event_type="camera_signal_lost",
                    message=f"Mat tin hieu camera {self.name}. Dang thu ket noi lai.",
                )
                self._release_capture()
                self._update_status("reconnecting")
                time.sleep(settings.camera_retry_seconds)
                continue

            frame = self._resize_frame(frame)
            self._frame_counter += 1
            if self._frame_counter % max(settings.detection_frame_interval, 1) == 0:
                self.last_detection_results = self.recognition_service.recognize(frame)

            annotated = self._draw_detections(frame.copy(), self.last_detection_results)
            self._handle_unknown_recording(annotated, self.last_detection_results)
            self._publish_frame(annotated)
            self._update_status("online", update_last_seen=True)

        self._stop_recording()
        self._release_capture()

    def _connect(self) -> bool:
        self._update_status("connecting")
        source = parse_source(self.source)
        if isinstance(source, int):
            backend = getattr(cv2, "CAP_DSHOW", 0)
            self.capture = cv2.VideoCapture(source, backend)
        else:
            self.capture = cv2.VideoCapture(source)

        if self.capture is None or not self.capture.isOpened():
            self.capture = None
            with self._lock:
                self.latest_frame = build_placeholder_frame(self.name, "Khong mo duoc camera")
            self._update_status("offline")
            self.event_service.log(
                camera_id=self.camera_id,
                level="error",
                event_type="camera_connect_failed",
                message=f"Khong the ket noi camera {self.name}.",
                details={"source": self.source},
            )
            return False

        self.event_service.log(
            camera_id=self.camera_id,
            level="info",
            event_type="camera_connected",
            message=f"Camera {self.name} da ket noi thanh cong.",
            details={"source": self.source},
        )
        self._update_status("online")
        return True

    def _release_capture(self) -> None:
        if self.capture is not None:
            self.capture.release()
            self.capture = None

    def _resize_frame(self, frame: Any) -> Any:
        height, width = frame.shape[:2]
        max_width = 960
        if width <= max_width:
            return frame
        scale = max_width / width
        return cv2.resize(frame, (int(width * scale), int(height * scale)))

    def _draw_detections(self, frame: Any, detections: list[dict[str, Any]]) -> Any:
        for detection in detections:
            x = detection["x"]
            y = detection["y"]
            w = detection["w"]
            h = detection["h"]
            is_unknown = detection["status"] == "unknown"
            color = (68, 111, 255) if is_unknown else (79, 209, 156)
            label = detection["label"]
            if detection["confidence"] is not None:
                label = f"{label} ({detection['confidence']:.0f})"
            cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
            cv2.rectangle(frame, (x, y - 28), (x + w, y), color, -1)
            cv2.putText(
                frame,
                label,
                (x + 8, y - 8),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )

        if self.recording:
            cv2.circle(frame, (30, 30), 10, (30, 30, 220), -1)
            cv2.putText(
                frame,
                "REC UNKNOWN",
                (50, 36),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (255, 255, 255),
                2,
                cv2.LINE_AA,
            )
        return frame

    def _handle_unknown_recording(self, frame: Any, detections: list[dict[str, Any]]) -> None:
        unknown_present = any(item["status"] == "unknown" for item in detections)
        now = time.time()

        if unknown_present:
            self.last_unknown_seen_at = now
            if not self.recording:
                self._start_recording(frame)
                if self.recording:
                    self.event_service.log(
                        camera_id=self.camera_id,
                        level="alert",
                        event_type="unknown_detected",
                        message=(
                            f"Phat hien unknown tai camera {self.name}. Bat dau quay video vao {self.recording_path}."
                        ),
                        details={"camera": self.name, "recording_path": str(self.recording_path)},
                    )
                else:
                    self.event_service.log(
                        camera_id=self.camera_id,
                        level="error",
                        event_type="recording_failed",
                        message=f"Phat hien unknown tai {self.name} nhung khong mo duoc file ghi hinh.",
                    )

        if self.recording and self.writer is not None:
            self.writer.write(frame)

        if self.recording and not unknown_present and self.last_unknown_seen_at is not None:
            if now - self.last_unknown_seen_at >= settings.unknown_stop_seconds:
                recording_path = str(self.recording_path) if self.recording_path else None
                self._stop_recording()
                self.event_service.log(
                    camera_id=self.camera_id,
                    level="info",
                    event_type="unknown_gone",
                    message=(
                        f"Unknown da bien mat hon {settings.unknown_stop_seconds} giay. Dung quay camera {self.name}. File luu tai {recording_path}."
                    ),
                    details={"recording_path": recording_path},
                )

    def _start_recording(self, frame: Any) -> None:
        camera_dir = settings.recordings_dir / f"camera_{self.camera_id}"
        camera_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        height, width = frame.shape[:2]
        path = camera_dir / f"unknown_{timestamp}.mp4"
        writer = cv2.VideoWriter(
            str(path),
            cv2.VideoWriter_fourcc(*"mp4v"),
            20.0,
            (width, height),
        )
        if not writer.isOpened():
            path = path.with_suffix(".avi")
            writer = cv2.VideoWriter(
                str(path),
                cv2.VideoWriter_fourcc(*"XVID"),
                20.0,
                (width, height),
            )

        self.writer = writer
        self.recording_path = path if writer.isOpened() else None
        self.recording = writer.isOpened()
        self._emit_state()

    def _stop_recording(self) -> None:
        if self.writer is not None:
            self.writer.release()
            self.writer = None
        self.recording = False
        self.recording_path = None
        self._emit_state()

    def _publish_frame(self, frame: Any) -> None:
        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        if not ok:
            return
        with self._lock:
            self.latest_frame = encoded.tobytes()
            self.latest_frame_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _update_status(self, status: str, *, update_last_seen: bool = False) -> None:
        now = time.time()
        status_changed = self.status != status
        should_sync_presence = update_last_seen and (now - self._last_presence_sync >= 5)

        if not status_changed and not should_sync_presence:
            return

        self.status = status
        with SessionLocal() as db:
            camera = db.get(Camera, self.camera_id)
            if camera is not None:
                camera.status = status
                if update_last_seen:
                    camera.last_seen = datetime.now()
                    self._last_presence_sync = now
                db.commit()

        if status_changed:
            self._emit_state()

    def _emit_state(self) -> None:
        self.event_service.emit_camera_state(self.snapshot())


class CameraManager:
    def __init__(
        self,
        recognition_service: FaceRecognitionService,
        event_service: EventService,
    ) -> None:
        self.recognition_service = recognition_service
        self.event_service = event_service
        self._workers: dict[int, CameraWorker] = {}
        self._lock = threading.Lock()

    def sync_from_db(self) -> None:
        with SessionLocal() as db:
            cameras = list(db.scalars(select(Camera).order_by(Camera.id.asc())))

        active_ids = {camera.id for camera in cameras if camera.is_active}
        with self._lock:
            current_ids = set(self._workers)

        for camera in cameras:
            if camera.is_active and camera.id not in current_ids:
                self.start_camera(camera)
            elif not camera.is_active and camera.id in current_ids:
                self.stop_camera(camera.id)

        for camera_id in current_ids - active_ids:
            self.stop_camera(camera_id)

    def start_camera(self, camera: Camera) -> None:
        with self._lock:
            if camera.id in self._workers:
                return
            worker = CameraWorker(camera, self.recognition_service, self.event_service)
            self._workers[camera.id] = worker
        worker.start()
        worker._emit_state()

    def stop_camera(self, camera_id: int) -> None:
        with self._lock:
            worker = self._workers.pop(camera_id, None)
        if worker is not None:
            worker.stop()

    def stop_all(self) -> None:
        with self._lock:
            ids = list(self._workers)
        for camera_id in ids:
            self.stop_camera(camera_id)

    def get_frame(self, camera_id: int) -> bytes | None:
        worker = self._workers.get(camera_id)
        if worker is None:
            return build_placeholder_frame("Camera", "Khong co stream")
        frame = worker.get_frame()
        if frame is not None:
            return frame
        return build_placeholder_frame(worker.name, "Dang cho frame dau tien")

    def list_states(self) -> list[dict[str, Any]]:
        with SessionLocal() as db:
            cameras = list(db.scalars(select(Camera).order_by(Camera.id.asc())))

        states: list[dict[str, Any]] = []
        for camera in cameras:
            worker = self._workers.get(camera.id)
            if worker is None:
                states.append(
                    {
                        "id": camera.id,
                        "name": camera.name,
                        "location": camera.location,
                        "source": camera.source,
                        "status": camera.status,
                        "recording": False,
                        "recording_path": None,
                        "last_frame_at": None,
                        "is_active": camera.is_active,
                    }
                )
            else:
                snapshot = worker.snapshot()
                snapshot["is_active"] = True
                states.append(snapshot)
        return states

    def toggle_camera(self, camera_id: int) -> dict[str, Any] | None:
        with SessionLocal() as db:
            camera = db.get(Camera, camera_id)
            if camera is None:
                return None
            camera.is_active = not camera.is_active
            if not camera.is_active:
                camera.status = "offline"
            db.commit()
            payload = {
                "id": camera.id,
                "name": camera.name,
                "source": camera.source,
                "location": camera.location,
                "is_active": camera.is_active,
            }

        if payload["is_active"]:
            with SessionLocal() as db:
                fresh_camera = db.get(Camera, camera_id)
                if fresh_camera is not None:
                    self.start_camera(fresh_camera)
        else:
            self.stop_camera(camera_id)

        return payload


def build_placeholder_frame(name: str, status: str) -> bytes:
    canvas = np.zeros((540, 960, 3), dtype=np.uint8)
    canvas[:, :] = (18, 22, 38)
    cv2.rectangle(canvas, (40, 40), (920, 500), (56, 73, 123), 2)
    cv2.putText(
        canvas,
        name,
        (70, 150),
        cv2.FONT_HERSHEY_DUPLEX,
        1.8,
        (242, 244, 255),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        status,
        (70, 230),
        cv2.FONT_HERSHEY_SIMPLEX,
        1.0,
        (162, 174, 216),
        2,
        cv2.LINE_AA,
    )
    cv2.putText(
        canvas,
        "SecureVision waiting for stream...",
        (70, 430),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.8,
        (115, 132, 189),
        2,
        cv2.LINE_AA,
    )
    ok, encoded = cv2.imencode(".jpg", canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        return b""
    return encoded.tobytes()
