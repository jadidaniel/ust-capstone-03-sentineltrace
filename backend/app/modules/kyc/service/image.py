"""CNN face screening for KYC onboarding (FR-12, primary engine).

The customer photo is embedded by a pretrained face CNN (FaceNet-style InceptionResnetV1 with an MTCNN face
detector, PyTorch, CPU) and compared by cosine similarity with embeddings of the watchlist reference photos.
Everything runs inside the service: no photo leaves it, no model tokens are spent, and the LLM router is
not involved. The optional vision-LLM second opinion of the prototype is not ported.

Result contract:
``status`` is ``match | no_match | inconclusive | unavailable | not_screened``; only ``match`` raises an alert.
A photo with no detectable face is ``inconclusive`` and an engine error is ``unavailable``: neither is ever a
silent clear. Face matching is a triage signal for a human; it is unreliable and can be biased.

torch and facenet-pytorch are optional (``requirements-cnn.txt``) and imported lazily. Weights are loaded from
``FACE_MODEL_DIR`` (default ``models/``); fetch them once with ``scripts/fetch_face_model.py``. Nothing is
downloaded at runtime.
"""

from __future__ import annotations

import io
import math
import os
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

from app.modules.kyc.service.screening import WatchEntry

FACE_MATCH_THRESHOLD_DEFAULT = (
    0.70  # cosine similarity; calibrate on real data before relying on it
)
# FR-KYC-04: the threshold is a config value (FACE_MATCH_THRESHOLD) and stays flagged uncalibrated
# until Model Risk approves a calibration report. Every result says so.
THRESHOLD_CALIBRATED = False
WEIGHTS_FILE = "20180402-114759-vggface2.pt"
MODEL_NAME = "facenet-vggface2"


class FaceEmbedder(Protocol):
    """Turns a PNG into a face embedding, or ``None`` when no face is found."""

    def embed(self, png: bytes) -> Sequence[float] | None: ...


class EngineUnavailableError(RuntimeError):
    """torch or the weights are missing, or inference failed."""


class TorchFaceEmbedder:
    """MTCNN detector + InceptionResnetV1 embedder. Loads lazily on first use, thread-safe."""

    def __init__(self, model_dir: str | Path | None = None) -> None:
        self.model_dir = Path(model_dir or os.getenv("FACE_MODEL_DIR") or "models")
        self._lock = threading.Lock()
        self._loaded: tuple[Any, Any, Any] | None = None

    def _load(self) -> tuple[Any, Any, Any]:
        with self._lock:
            if self._loaded is not None:
                return self._loaded
            try:
                import torch
                from facenet_pytorch import MTCNN, InceptionResnetV1
            except ImportError as exc:
                raise EngineUnavailableError("torch / facenet-pytorch are not installed") from exc
            weights = self.model_dir / WEIGHTS_FILE
            if not weights.is_file():
                raise EngineUnavailableError(
                    "face model weights not found; run scripts/fetch_face_model.py"
                )
            try:
                net = InceptionResnetV1(pretrained=None, classify=False)
                net.load_state_dict(
                    torch.load(weights, map_location="cpu", weights_only=True), strict=False
                )
                net.eval()
                detector = MTCNN(
                    image_size=160, margin=14, select_largest=True, post_process=True, device="cpu"
                )
            except Exception as exc:  # corrupt weights etc.
                raise EngineUnavailableError(
                    f"face model could not be loaded: {type(exc).__name__}"
                ) from exc
            self._loaded = (torch, detector, net)
            return self._loaded

    def embed(self, png: bytes) -> Sequence[float] | None:
        torch, detector, net = self._load()
        from PIL import Image

        try:
            with Image.open(io.BytesIO(png)) as img:
                face = detector(img.convert("RGB"))  # aligned, cropped, standardised tensor or None
            if face is None:
                return None
            with torch.no_grad():
                vec = net(face.unsqueeze(0))[0]
            return [float(x) for x in vec.tolist()]
        except EngineUnavailableError:
            raise
        except Exception as exc:
            raise EngineUnavailableError(f"face inference failed: {type(exc).__name__}") from exc


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def resolve_face_threshold(threshold: float | None = None) -> float:
    value = (
        threshold
        if threshold is not None
        else float(os.getenv("FACE_MATCH_THRESHOLD") or FACE_MATCH_THRESHOLD_DEFAULT)
    )
    if not 0 < value <= 1:
        raise ValueError("face match threshold must be in (0, 1]")
    return value


class CnnFaceScreener:
    """Embeds the watchlist reference photos once, then screens customer photos against them."""

    def __init__(
        self,
        embedder: FaceEmbedder,
        references: Sequence[WatchEntry],
        reference_photos: dict[str, bytes],
        threshold: float | None = None,
    ) -> None:
        self.embedder = embedder
        self.threshold = resolve_face_threshold(threshold)
        self._entries = [e for e in references if e.entity_id in reference_photos]
        self._photos = reference_photos
        self._index: dict[str, Sequence[float]] | None = None
        self._lock = threading.Lock()

    def _reference_index(self) -> dict[str, Sequence[float]]:
        with self._lock:
            if self._index is None:  # built once; references with no detectable face are skipped
                index: dict[str, Sequence[float]] = {}
                for entry in self._entries:
                    vec = self.embedder.embed(self._photos[entry.entity_id])
                    if vec is not None:
                        index[entry.entity_id] = vec
                self._index = index
            return self._index

    def screen(self, photo_png: bytes) -> dict[str, Any]:
        """``photo_png`` must already be sanitised (``sanitize_photo``). Never raises on engine problems."""
        try:
            index = self._reference_index()
            if not index:
                return {
                    "status": "not_screened",
                    "triggers_alert": False,
                    "provider": "cnn",
                    "threshold_calibrated": THRESHOLD_CALIBRATED,
                    "note": "no face found in any watchlist reference photo",
                }
            vec = self.embedder.embed(photo_png)
        except EngineUnavailableError as exc:
            return {
                "status": "unavailable",
                "triggers_alert": False,
                "provider": "cnn",
                "threshold_calibrated": THRESHOLD_CALIBRATED,
                "note": f"face check unavailable: {exc}",
            }
        if vec is None:
            return {
                "status": "inconclusive",
                "triggers_alert": False,
                "provider": "cnn",
                "threshold_calibrated": THRESHOLD_CALIBRATED,
                "matches": [],
                "note": "no face detected in the customer photo; not a clear",
            }
        entity_id, best = max(
            ((eid, cosine(vec, ref)) for eid, ref in index.items()), key=lambda p: p[1]
        )
        if best >= self.threshold:
            return {
                "status": "match",
                "triggers_alert": True,
                "provider": "cnn",
                "threshold_calibrated": THRESHOLD_CALIBRATED,
                "threshold": self.threshold,
                "matches": [
                    {
                        "entity_id": entity_id,
                        "confidence": round(best, 4),
                        "match_type": "image",
                        "threshold": self.threshold,
                    }
                ],
                "note": f"CNN face similarity {best:.2f} at or above {self.threshold:.2f}",
            }
        return {
            "status": "no_match",
            "triggers_alert": False,
            "provider": "cnn",
            "threshold_calibrated": THRESHOLD_CALIBRATED,
            "matches": [],
            "note": f"best CNN face similarity {best:.2f} below {self.threshold:.2f}",
        }
