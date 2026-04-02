from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.core.config import settings

try:
    import torch
    from PIL import Image
    from facenet_pytorch import InceptionResnetV1, MTCNN
    from ultralytics import YOLO
except Exception:
    torch = None
    Image = None
    InceptionResnetV1 = None
    MTCNN = None
    YOLO = None


EMBEDDING_SIZE = 160


def slugify_name(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip())
    return slug.strip("_") or "guest"


class FaceRecognitionService:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.face_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )

        self.recognizer = None
        self.label_map: dict[int, str] = {}
        self.known_embeddings: dict[str, np.ndarray] = {}
        self.model_ready = False
        self.engine_name = "none"
        self.device = "cpu"

        self.lbph_available = hasattr(cv2, "face") and hasattr(
            cv2.face,
            "LBPHFaceRecognizer_create",
        )
        if self.lbph_available:
            self.recognizer = cv2.face.LBPHFaceRecognizer_create()

        self.deep_dependencies_available = all(
            dependency is not None
            for dependency in (torch, Image, InceptionResnetV1, MTCNN, YOLO)
        )
        self.deep_recognition_available = False
        self.face_model = None
        self.facenet = None
        self.mtcnn = None

        if self.deep_dependencies_available and settings.external_face_model_path.exists():
            try:
                self.device = "cuda" if torch.cuda.is_available() else "cpu"
                self.face_model = YOLO(str(settings.external_face_model_path)).to(self.device)
                self.facenet = InceptionResnetV1(pretrained="vggface2").eval().to(self.device)
                self.mtcnn = MTCNN(image_size=EMBEDDING_SIZE, margin=20, device=self.device)
                self.deep_recognition_available = True
            except Exception:
                self.face_model = None
                self.facenet = None
                self.mtcnn = None
                self.deep_recognition_available = False
                self.device = "cpu"

        self.recognition_available = self.deep_recognition_available or self.lbph_available
        self.reload_known_embeddings()

    def save_uploaded_face(self, person_name: str, file_name: str, content: bytes) -> Path:
        folder_name = slugify_name(person_name)
        person_dir = settings.faces_dir / folder_name
        person_dir.mkdir(parents=True, exist_ok=True)

        safe_name = slugify_name(Path(file_name).stem)
        extension = Path(file_name).suffix or ".jpg"
        destination = person_dir / f"{safe_name}{extension}"
        destination.write_bytes(content)
        return destination

    def train_model(self) -> dict[str, Any]:
        if self.deep_recognition_available:
            return self._train_deep_embeddings()
        if self.lbph_available and self.recognizer is not None:
            return self._train_lbph_model()

        with self.lock:
            self.model_ready = False
            self.label_map = {}
            self.engine_name = "none"
        return {
            "trained": False,
            "reason": "No face recognition backend is available.",
        }

    def recognize(self, frame: Any) -> list[dict[str, Any]]:
        if self.deep_recognition_available and self.face_model is not None and self.facenet is not None:
            return self._recognize_with_deep_model(frame)
        return self._recognize_with_lbph(frame)

    def reload_known_embeddings(self) -> dict[str, np.ndarray]:
        combined: dict[str, list[np.ndarray]] = {}
        for directory in (settings.external_embeddings_dir, settings.embeddings_dir):
            if not directory.exists():
                continue

            for file_path in directory.glob("*.npy"):
                try:
                    raw_embeddings = np.load(file_path)
                except Exception:
                    continue

                embeddings = np.asarray(raw_embeddings, dtype=np.float32)
                if embeddings.ndim == 1:
                    embeddings = embeddings.reshape(1, -1)
                if embeddings.size == 0:
                    continue

                display_name = self._display_name_from_path(file_path)
                combined.setdefault(display_name, []).append(embeddings)

        with self.lock:
            self.known_embeddings = {
                name: np.vstack(parts).astype(np.float32)
                for name, parts in combined.items()
            }
            if self.deep_recognition_available:
                self.model_ready = bool(self.known_embeddings)
                self.engine_name = "yolo_facenet"

        return self.known_embeddings

    def _train_deep_embeddings(self) -> dict[str, Any]:
        people: list[str] = []
        sample_count = 0

        for file_path in settings.embeddings_dir.glob("*.npy"):
            try:
                file_path.unlink()
            except OSError:
                pass

        for person_dir in sorted(settings.faces_dir.iterdir()):
            if not person_dir.is_dir():
                continue

            embeddings: list[np.ndarray] = []
            for image_path in person_dir.iterdir():
                if not image_path.is_file():
                    continue
                embedding = self._embedding_from_image_file(image_path)
                if embedding is None:
                    continue
                embeddings.append(embedding)

            if not embeddings:
                continue

            array = np.vstack(embeddings).astype(np.float32)
            destination = settings.embeddings_dir / f"{person_dir.name}.npy"
            np.save(destination, array)
            people.append(person_dir.name.replace("_", " "))
            sample_count += len(embeddings)

        self.reload_known_embeddings()

        external_people = sorted(self.known_embeddings)
        if self.known_embeddings:
            with self.lock:
                self.model_ready = True
                self.engine_name = "yolo_facenet"
            return {
                "trained": True,
                "engine": "yolo_facenet",
                "people": external_people,
                "sample_count": sample_count,
                "external_embeddings_dir": str(settings.external_embeddings_dir),
            }

        with self.lock:
            self.model_ready = False
            self.engine_name = "yolo_facenet"
        return {
            "trained": False,
            "engine": "yolo_facenet",
            "reason": "No embeddings available from uploads or external project.",
        }

    def _train_lbph_model(self) -> dict[str, Any]:
        if self.recognizer is None:
            return {"trained": False, "reason": "LBPH recognizer is not available."}

        samples: list[Any] = []
        labels: list[int] = []
        label_map: dict[int, str] = {}

        with self.lock:
            label_id = 0
            for person_dir in sorted(settings.faces_dir.iterdir()):
                if not person_dir.is_dir():
                    continue

                image_paths = [path for path in person_dir.iterdir() if path.is_file()]
                if not image_paths:
                    continue

                valid_samples = 0
                for image_path in image_paths:
                    image = cv2.imread(str(image_path))
                    if image is None:
                        continue
                    face = self._extract_training_face(image)
                    if face is None:
                        continue
                    samples.append(face)
                    labels.append(label_id)
                    valid_samples += 1

                if valid_samples > 0:
                    label_map[label_id] = person_dir.name.replace("_", " ")
                    label_id += 1

            if not samples:
                self.model_ready = False
                self.label_map = {}
                self.engine_name = "lbph"
                return {"trained": False, "engine": "lbph", "reason": "No valid known-face samples found."}

            self.recognizer.train(samples, np.array(labels))
            self.label_map = label_map
            self.model_ready = True
            self.engine_name = "lbph"

        return {
            "trained": True,
            "engine": "lbph",
            "people": list(label_map.values()),
            "sample_count": len(samples),
        }

    def _recognize_with_deep_model(self, frame: Any) -> list[dict[str, Any]]:
        if self.face_model is None or self.facenet is None:
            return []

        frame_height, frame_width = frame.shape[:2]
        try:
            results = self.face_model.predict(
                frame,
                conf=settings.deep_face_detection_confidence,
                device=self.device,
                verbose=False,
            )
        except Exception:
            return []

        detections: list[dict[str, Any]] = []
        with self.lock:
            known_embeddings = {
                name: embeddings.copy()
                for name, embeddings in self.known_embeddings.items()
            }

        for result in results:
            for box in getattr(result, "boxes", []):
                try:
                    x1, y1, x2, y2 = map(int, box.xyxy[0].tolist())
                except Exception:
                    continue

                x1 = max(0, x1 - 10)
                y1 = max(0, y1 - 10)
                x2 = min(frame_width, x2 + 10)
                y2 = min(frame_height, y2 + 10)
                if x2 <= x1 or y2 <= y1:
                    continue

                face_crop = frame[y1:y2, x1:x2]
                embedding = self._embedding_from_bgr_face(face_crop)
                if embedding is None:
                    continue

                best_name = "Unknown"
                best_score = 0.0
                for name, embedding_bank in known_embeddings.items():
                    scores = [self.cosine_similarity(embedding, known) for known in embedding_bank]
                    if scores:
                        score = float(max(scores))
                        if score > best_score:
                            best_score = score
                            best_name = name

                is_known = best_score >= settings.face_similarity_threshold and bool(known_embeddings)
                detections.append(
                    {
                        "x": int(x1),
                        "y": int(y1),
                        "w": int(x2 - x1),
                        "h": int(y2 - y1),
                        "label": best_name if is_known else "Unknown",
                        "status": "known" if is_known else "unknown",
                        "confidence": round(best_score * 100, 2),
                    }
                )

        with self.lock:
            self.model_ready = bool(known_embeddings)
            self.engine_name = "yolo_facenet"
        return detections

    def _recognize_with_lbph(self, frame: Any) -> list[dict[str, Any]]:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        detected_faces = self.face_cascade.detectMultiScale(
            gray,
            scaleFactor=1.2,
            minNeighbors=5,
            minSize=(70, 70),
        )

        results: list[dict[str, Any]] = []
        with self.lock:
            for x, y, w, h in detected_faces:
                face_roi = cv2.resize(gray[y : y + h, x : x + w], (200, 200))
                status = "unknown"
                label = "Unknown"
                confidence: float | None = None

                if self.model_ready and self.recognizer is not None:
                    predicted_label, raw_confidence = self.recognizer.predict(face_roi)
                    confidence = float(raw_confidence)
                    person_name = self.label_map.get(predicted_label)
                    if person_name and confidence <= settings.face_confidence_threshold:
                        status = "known"
                        label = person_name

                results.append(
                    {
                        "x": int(x),
                        "y": int(y),
                        "w": int(w),
                        "h": int(h),
                        "label": label,
                        "status": status,
                        "confidence": confidence,
                    }
                )

        return results

    def _embedding_from_image_file(self, image_path: Path) -> np.ndarray | None:
        if Image is None or self.mtcnn is None or self.facenet is None or torch is None:
            return None

        try:
            image = Image.open(image_path).convert("RGB")
        except Exception:
            return None

        try:
            face_tensor = self.mtcnn(image)
        except Exception:
            face_tensor = None

        if face_tensor is None:
            image_bgr = cv2.imread(str(image_path))
            if image_bgr is None:
                return None
            return self._embedding_from_bgr_face(image_bgr)

        face_tensor = face_tensor.unsqueeze(0).to(self.device)
        with torch.no_grad():
            embedding = self.facenet(face_tensor)[0].cpu().numpy().astype(np.float32)
        return embedding

    def _embedding_from_bgr_face(self, face_image: np.ndarray) -> np.ndarray | None:
        if self.facenet is None or torch is None or face_image is None or face_image.size == 0:
            return None

        try:
            resized = cv2.resize(face_image, (EMBEDDING_SIZE, EMBEDDING_SIZE))
            rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB)
            tensor = torch.tensor(rgb).permute(2, 0, 1).float().div(255).sub(0.5).div(0.5)
            tensor = tensor.unsqueeze(0).to(self.device)
            with torch.no_grad():
                embedding = self.facenet(tensor)[0].cpu().numpy().astype(np.float32)
            return embedding
        except Exception:
            return None

    def _extract_training_face(self, image: Any) -> Any | None:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        detected_faces = self.face_cascade.detectMultiScale(
            gray,
            scaleFactor=1.2,
            minNeighbors=5,
            minSize=(70, 70),
        )
        if len(detected_faces) == 0:
            return cv2.resize(gray, (200, 200))

        x, y, w, h = detected_faces[0]
        return cv2.resize(gray[y : y + h, x : x + w], (200, 200))

    def _display_name_from_path(self, file_path: Path) -> str:
        return file_path.stem.replace("_", " ")

    @staticmethod
    def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
        denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denominator == 0:
            return 0.0
        return float(np.dot(a, b) / denominator)
