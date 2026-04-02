from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import generate_reset_token, hash_password, hash_reset_token, verify_password
from app.models import Camera, EventLog, KnownFace, PasswordResetToken, User


router = APIRouter()
templates = Jinja2Templates(directory=str(settings.templates_dir))


def get_current_user(request: Request, db: Session) -> User | None:
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    return db.get(User, user_id)


def auth_response(
    request: Request,
    mode: str,
    *,
    error: str | None = None,
    success: str | None = None,
    email_value: str = "",
    awaiting_otp: bool = False,
    status_code: int = 200,
):
    return templates.TemplateResponse(
        "auth.html",
        {
            "request": request,
            "mode": mode,
            "error": error,
            "success": success,
            "email_value": email_value,
            "awaiting_otp": awaiting_otp,
        },
        status_code=status_code,
    )


def get_valid_reset_token(db: Session, user_id: int, otp_code: str) -> PasswordResetToken | None:
    otp_code = otp_code.strip()
    if not otp_code:
        return None

    return db.scalar(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user_id,
            PasswordResetToken.token_hash == hash_reset_token(otp_code),
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.expires_at >= datetime.utcnow(),
        )
    )


def generate_unique_reset_code(db: Session) -> str:
    for _ in range(10):
        otp_code = generate_reset_token()
        exists = db.scalar(
            select(PasswordResetToken.id).where(
                PasswordResetToken.token_hash == hash_reset_token(otp_code),
            )
        )
        if exists is None:
            return otp_code
    raise RuntimeError("Could not generate unique OTP.")


@router.get("/")
def home(request: Request, db: Session = Depends(get_db)):
    if get_current_user(request, db):
        return RedirectResponse(url="/dashboard", status_code=303)
    return RedirectResponse(url="/login", status_code=303)


@router.get("/login")
def login_page(request: Request, db: Session = Depends(get_db)):
    if get_current_user(request, db):
        return RedirectResponse(url="/dashboard", status_code=303)
    return auth_response(request, "login")


@router.get("/register")
def register_page(request: Request, db: Session = Depends(get_db)):
    if get_current_user(request, db):
        return RedirectResponse(url="/dashboard", status_code=303)
    return auth_response(request, "register")


@router.post("/register")
def register_action(
    request: Request,
    full_name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(get_db),
):
    if password != confirm_password:
        return auth_response(
            request,
            "register",
            error="Mat khau xac nhan khong khop.",
            status_code=400,
        )

    existing = db.scalar(select(User).where(User.email == email.strip().lower()))
    if existing:
        return auth_response(
            request,
            "register",
            error="Email nay da ton tai.",
            status_code=400,
        )

    user = User(
        full_name=full_name.strip(),
        email=email.strip().lower(),
        password_hash=hash_password(password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    request.session["user_id"] = user.id
    request.app.state.event_service.log(
        camera_id=None,
        level="info",
        event_type="user_registered",
        message=f"Nguoi dung {user.email} da dang ky he thong.",
    )
    return RedirectResponse(url="/dashboard", status_code=303)


@router.post("/login")
def login_action(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None or not verify_password(password, user.password_hash):
        return auth_response(
            request,
            "login",
            error="Sai email hoac mat khau.",
            status_code=400,
        )

    request.session["user_id"] = user.id
    request.app.state.event_service.log(
        camera_id=None,
        level="info",
        event_type="user_login",
        message=f"Nguoi dung {user.email} da dang nhap.",
    )
    return RedirectResponse(url="/dashboard", status_code=303)


@router.get("/forgot-password")
def forgot_password_page(request: Request):
    return auth_response(request, "forgot")


@router.post("/forgot-password")
def forgot_password_action(
    request: Request,
    email: str = Form(...),
    db: Session = Depends(get_db),
):
    normalized_email = email.strip().lower()
    if not request.app.state.email_service.is_configured():
        return auth_response(
            request,
            "forgot",
            error="Chuc nang gui email chua duoc cau hinh. Hay cap nhat SMTP Gmail trong file .env.",
            email_value=normalized_email,
            status_code=400,
        )

    user = db.scalar(select(User).where(User.email == normalized_email))
    success_message = "Neu email ton tai trong he thong, ma OTP da duoc gui den Gmail vua nhap."

    if user is None:
        return auth_response(
            request,
            "forgot",
            success=success_message,
            email_value=normalized_email,
            awaiting_otp=True,
        )

    now = datetime.utcnow()
    existing_tokens = db.scalars(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
    ).all()
    for existing_token in existing_tokens:
        existing_token.used_at = now

    otp_code = generate_unique_reset_code(db)
    reset_token = PasswordResetToken(
        user_id=user.id,
        token_hash=hash_reset_token(otp_code),
        expires_at=now + timedelta(minutes=settings.password_reset_expire_minutes),
    )
    db.add(reset_token)

    try:
        db.flush()
        request.app.state.email_service.send_password_reset_email(
            to_email=user.email,
            recipient_name=user.full_name,
            otp_code=otp_code,
        )
    except Exception:
        db.rollback()
        return auth_response(
            request,
            "forgot",
            error="Khong gui duoc ma OTP. Kiem tra lai cau hinh Gmail SMTP va App Password.",
            email_value=normalized_email,
            status_code=500,
        )

    db.commit()
    request.app.state.event_service.log(
        camera_id=None,
        level="info",
        event_type="password_reset_requested",
        message=f"Nguoi dung {user.email} yeu cau dat lai mat khau bang OTP.",
    )
    return auth_response(
        request,
        "forgot",
        success=success_message,
        email_value=normalized_email,
        awaiting_otp=True,
    )


@router.post("/forgot-password/verify")
def verify_forgot_password_otp(
    request: Request,
    email: str = Form(...),
    otp_code: str = Form(...),
    new_password: str = Form(...),
    confirm_password: str = Form(...),
    db: Session = Depends(get_db),
):
    normalized_email = email.strip().lower()
    if new_password != confirm_password:
        return auth_response(
            request,
            "forgot",
            error="Mat khau xac nhan khong khop.",
            email_value=normalized_email,
            awaiting_otp=True,
            status_code=400,
        )

    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None:
        return auth_response(
            request,
            "forgot",
            error="Email hoac ma OTP khong hop le.",
            email_value=normalized_email,
            awaiting_otp=True,
            status_code=400,
        )

    token_record = get_valid_reset_token(db, user.id, otp_code)
    if token_record is None:
        return auth_response(
            request,
            "forgot",
            error="Ma OTP khong hop le hoac da het han.",
            email_value=normalized_email,
            awaiting_otp=True,
            status_code=400,
        )

    now = datetime.utcnow()
    user.password_hash = hash_password(new_password)
    token_record.used_at = now

    other_tokens = db.scalars(
        select(PasswordResetToken).where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
            PasswordResetToken.id != token_record.id,
        )
    ).all()
    for other_token in other_tokens:
        other_token.used_at = now

    db.commit()
    request.app.state.event_service.log(
        camera_id=None,
        level="info",
        event_type="password_reset_completed",
        message=f"Nguoi dung {user.email} da dat lai mat khau thanh cong bang OTP.",
    )
    return auth_response(
        request,
        "login",
        success="Dat lai mat khau thanh cong. Ban co the dang nhap ngay.",
    )


@router.get("/reset-password")
def reset_password_page():
    return RedirectResponse(url="/forgot-password", status_code=303)


@router.get("/logout")
def logout_action(request: Request):
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)


@router.get("/dashboard")
def dashboard(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is None:
        return RedirectResponse(url="/login", status_code=303)

    recognition_service = request.app.state.recognition_service
    cameras = request.app.state.camera_manager.list_states()
    logs = request.app.state.event_service.recent_logs(limit=15)
    known_faces = [
        {"name": face.name, "image_path": face.image_path, "created_at": face.created_at}
        for face in db.scalars(select(KnownFace).order_by(desc(KnownFace.created_at)).limit(12))
    ]

    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    alerts_today = db.scalar(
        select(func.count(EventLog.id)).where(
            EventLog.event_type == "unknown_detected",
            EventLog.created_at >= today,
        )
    ) or 0
    total_cameras = db.scalar(select(func.count(Camera.id))) or 0
    known_face_count = db.scalar(select(func.count(KnownFace.id))) or 0
    active_streams = len([camera for camera in cameras if camera["status"] == "online"])
    offline_cameras = len([camera for camera in cameras if camera["status"] != "online"])

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "user": user,
            "cameras": cameras,
            "logs": logs,
            "known_faces": known_faces,
            "stats": {
                "total_cameras": total_cameras,
                "active_streams": active_streams,
                "offline_cameras": offline_cameras,
                "known_faces": known_face_count,
                "alerts_today": alerts_today,
            },
            "recognition_available": recognition_service.recognition_available,
            "recognition_engine": recognition_service.engine_name,
            "external_face_project_dir": str(settings.external_face_project_dir),
        },
    )


@router.post("/cameras")
def create_camera(
    request: Request,
    name: str = Form(...),
    source: str = Form(...),
    location: str = Form("Khu vuc chua dat ten"),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if user is None:
        return RedirectResponse(url="/login", status_code=303)

    camera = Camera(
        name=name.strip(),
        source=source.strip(),
        location=location.strip() or "Khu vuc chua dat ten",
        is_active=True,
        status="idle",
    )
    db.add(camera)
    db.commit()
    db.refresh(camera)

    request.app.state.camera_manager.start_camera(camera)
    request.app.state.event_service.log(
        camera_id=camera.id,
        level="info",
        event_type="camera_added",
        message=f"Da them camera {camera.name}.",
        details={"source": camera.source, "location": camera.location},
    )
    return RedirectResponse(url="/dashboard", status_code=303)


@router.post("/cameras/{camera_id}/toggle")
def toggle_camera(camera_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is None:
        return RedirectResponse(url="/login", status_code=303)

    payload = request.app.state.camera_manager.toggle_camera(camera_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Camera not found")

    request.app.state.event_service.log(
        camera_id=payload["id"],
        level="info",
        event_type="camera_toggled",
        message=f"Camera {payload['name']} da duoc {'bat' if payload['is_active'] else 'tat'}.",
        details={"active": payload["is_active"]},
    )
    return RedirectResponse(url="/dashboard", status_code=303)


@router.post("/faces")
async def upload_face(
    request: Request,
    name: str = Form(...),
    image: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if user is None:
        return RedirectResponse(url="/login", status_code=303)

    content = await image.read()
    if not content:
        return RedirectResponse(url="/dashboard", status_code=303)

    saved_path = request.app.state.recognition_service.save_uploaded_face(name, image.filename or "face.jpg", content)
    known_face = KnownFace(name=name.strip(), image_path=str(saved_path))
    db.add(known_face)
    db.commit()

    train_result = request.app.state.recognition_service.train_model()
    request.app.state.event_service.log(
        camera_id=None,
        level="info",
        event_type="known_face_added",
        message=f"Da them du lieu khuon mat {name.strip()}.",
        details={"train_result": train_result},
    )
    return RedirectResponse(url="/dashboard", status_code=303)


@router.get("/api/logs/history")
def logs_history(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Login required")
    return JSONResponse(request.app.state.event_service.recent_logs(limit=30))


@router.get("/api/dashboard/state")
def dashboard_state(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Login required")
    return JSONResponse({"cameras": request.app.state.camera_manager.list_states()})


@router.get("/api/cameras/{camera_id}/stream")
async def stream_camera(camera_id: int, request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Login required")

    async def frame_generator():
        while True:
            frame = request.app.state.camera_manager.get_frame(camera_id)
            if frame is None:
                await asyncio.sleep(0.15)
                continue
            yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"
            await asyncio.sleep(0.08)

    return StreamingResponse(
        frame_generator(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@router.websocket("/ws/logs")
async def logs_websocket(websocket: WebSocket):
    await websocket.app.state.event_service.hub.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        await websocket.app.state.event_service.hub.disconnect(websocket)
