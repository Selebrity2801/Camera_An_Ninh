from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus


BASE_DIR = Path(__file__).resolve().parents[2]
DB_PATH = BASE_DIR / "surveillance.db"
ENV_PATH = BASE_DIR / ".env"


def load_env_file(path: Path) -> None:
    if not path.exists():
        return

    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue

        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


load_env_file(ENV_PATH)
DEFAULT_EXTERNAL_PROJECT_DIR = Path(os.getenv("EXTERNAL_FACE_PROJECT_DIR", r"D:\phcdcmr"))


def env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def build_database_url() -> str:
    explicit_database_url = os.getenv("DATABASE_URL", "").strip()
    if explicit_database_url:
        return explicit_database_url

    postgres_db = os.getenv("POSTGRES_DB", "").strip()
    postgres_user = os.getenv("POSTGRES_USER", "").strip()
    postgres_password = os.getenv("POSTGRES_PASSWORD", "").strip()
    if not any((postgres_db, postgres_user, postgres_password)):
        return f"sqlite:///{DB_PATH.as_posix()}"

    missing = [
        name
        for name, value in (
            ("POSTGRES_DB", postgres_db),
            ("POSTGRES_USER", postgres_user),
            ("POSTGRES_PASSWORD", postgres_password),
        )
        if not value
    ]
    if missing:
        missing_values = ", ".join(missing)
        raise RuntimeError(f"Incomplete PostgreSQL configuration. Missing values: {missing_values}")

    postgres_host = os.getenv("POSTGRES_HOST", "localhost").strip() or "localhost"
    postgres_port = os.getenv("POSTGRES_PORT", "5432").strip() or "5432"
    quoted_user = quote_plus(postgres_user)
    quoted_password = quote_plus(postgres_password)
    quoted_database = quote_plus(postgres_db)
    return (
        f"postgresql+psycopg://{quoted_user}:{quoted_password}"
        f"@{postgres_host}:{postgres_port}/{quoted_database}"
    )


@dataclass(slots=True)
class Settings:
    app_name: str = "SecureVision"
    base_dir: Path = BASE_DIR
    templates_dir: Path = BASE_DIR / "app" / "templates"
    static_dir: Path = BASE_DIR / "app" / "static"
    secret_key: str = os.getenv("APP_SECRET_KEY", "change-me-please")
    database_url: str = build_database_url()
    public_base_url: str = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
    unknown_stop_seconds: int = int(os.getenv("UNKNOWN_STOP_SECONDS", "5"))
    face_confidence_threshold: int = int(os.getenv("FACE_CONFIDENCE_THRESHOLD", "70"))
    face_similarity_threshold: float = float(os.getenv("FACE_SIMILARITY_THRESHOLD", "0.75"))
    deep_face_detection_confidence: float = float(os.getenv("DEEP_FACE_DETECTION_CONFIDENCE", "0.5"))
    camera_retry_seconds: float = float(os.getenv("CAMERA_RETRY_SECONDS", "2"))
    detection_frame_interval: int = int(os.getenv("DETECTION_FRAME_INTERVAL", "3"))
    password_reset_expire_minutes: int = int(os.getenv("PASSWORD_RESET_EXPIRE_MINUTES", "30"))
    smtp_host: str = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_username: str = os.getenv("SMTP_USERNAME", "").strip()
    smtp_password: str = os.getenv("SMTP_PASSWORD", "").strip()
    smtp_use_tls: bool = env_bool("SMTP_USE_TLS", True)
    smtp_from_email: str = os.getenv("SMTP_FROM_EMAIL", os.getenv("SMTP_USERNAME", "")).strip()
    smtp_from_name: str = os.getenv("SMTP_FROM_NAME", "SecureVision").strip()
    storage_dir: Path = BASE_DIR / "storage"
    recordings_dir: Path = storage_dir / "recordings"
    faces_dir: Path = storage_dir / "faces"
    uploads_dir: Path = storage_dir / "uploads"
    embeddings_dir: Path = storage_dir / "embeddings"
    external_face_project_dir: Path = DEFAULT_EXTERNAL_PROJECT_DIR

    @property
    def smtp_enabled(self) -> bool:
        return bool(
            self.smtp_host
            and self.smtp_port
            and self.smtp_username
            and self.smtp_password
            and self.smtp_from_email
        )

    @property
    def external_embeddings_dir(self) -> Path:
        return self.external_face_project_dir / "embeddings_khai_sen"

    @property
    def external_face_model_path(self) -> Path:
        return self.external_face_project_dir / "yolov8n-face-lindevs.pt"


settings = Settings()

for folder in (
    settings.storage_dir,
    settings.recordings_dir,
    settings.faces_dir,
    settings.uploads_dir,
    settings.embeddings_dir,
):
    folder.mkdir(parents=True, exist_ok=True)
