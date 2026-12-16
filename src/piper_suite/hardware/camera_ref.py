"""Fixed external-camera pose reference and drift check based on ArUco markers.

Register once (``register_reference``) while the camera is at its ideal pose, then compare
later frames (``check_drift``). Pixel displacement of the four marker corners is compared; no
camera intrinsics are needed. Pure functions here have no hardware dependency.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from piper_suite.errors import ValidationError

ARUCO_DICT_NAME = "DICT_5X5_100"
REQUIRED_IDS: tuple[int, ...] = (0, 1, 2, 3)
DEFAULT_REF_DIR = Path("configs/camera_reference")
REFERENCE_JSON = "reference.json"
REFERENCE_PNG = "reference.png"

DEFAULT_REGISTER_FRAMES = 30
DEFAULT_CHECK_FRAMES = 10
DEFAULT_WARN_PX = 2.0
DEFAULT_FAIL_PX = 10.0
DEFAULT_WARN_DEG = 0.3
DEFAULT_FAIL_DEG = 1.0

STATUS_OK = "OK"
STATUS_WARN = "WARN"
STATUS_FAIL = "FAIL"

Corners = dict[int, np.ndarray]  # marker id -> (4, 2) float32 pixel corners


def _detector() -> cv2.aruco.ArucoDetector:
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, ARUCO_DICT_NAME))
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    return cv2.aruco.ArucoDetector(dictionary, params)


def _to_gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 2:
        return image
    return cv2.cvtColor(image, cv2.COLOR_RGB2GRAY)


def detect_markers(image: np.ndarray, detector: cv2.aruco.ArucoDetector | None = None) -> Corners:
    """Detect ArUco markers in an RGB (or gray) image; returns ``{id: (4,2) corners}``."""
    detector = detector or _detector()
    corners, ids, _ = detector.detectMarkers(_to_gray(image))
    if ids is None:
        return {}
    return {int(i): np.asarray(c, dtype=np.float32).reshape(4, 2) for i, c in zip(ids.ravel(), corners)}


def _missing(found: Corners, required: Sequence[int]) -> list[int]:
    return [i for i in required if i not in found]


@dataclass(frozen=True)
class ReferenceResult:
    """Outcome of aggregating several frames for reference registration."""

    corners: Corners
    occurrences: dict[int, int]
    frames: int


def aggregate_reference(
    images: Sequence[np.ndarray],
    required_ids: Sequence[int] = REQUIRED_IDS,
) -> ReferenceResult:
    """Detect markers in every image; every required id must appear in every frame.

    Raises ``ValidationError`` listing per-id occurrence and the missing ids otherwise.
    """
    if not images:
        raise ValidationError("没有可用于登记基准的相机帧")
    detector = _detector()
    per_frame = [detect_markers(img, detector) for img in images]
    n = len(per_frame)
    occurrences = {i: sum(1 for f in per_frame if i in f) for i in required_ids}
    bad = [i for i, c in occurrences.items() if c < n]
    if bad:
        stats = "；".join(f"ID {i}: {occurrences[i]}/{n} ({100 * occurrences[i] / n:.0f}%)" for i in required_ids)
        detail = "、".join(f"ID {i}（缺 {n - occurrences[i]} 帧）" for i in bad)
        raise ValidationError(f"基准登记失败，以下标签没有在每一帧都被检测到：{detail}。出现率：{stats}")
    corners = {
        i: np.median(np.stack([f[i] for f in per_frame]), axis=0).astype(np.float32) for i in required_ids
    }
    return ReferenceResult(corners=corners, occurrences=occurrences, frames=n)


def save_reference(
    ref_dir: Path,
    result: ReferenceResult,
    image: np.ndarray,
    *,
    device_path: str,
    force: bool = False,
) -> Path:
    """Write ``reference.json`` and ``reference.png`` (image is RGB)."""
    ref_dir = Path(ref_dir)
    json_path = ref_dir / REFERENCE_JSON
    if json_path.exists() and not force:
        raise ValidationError(f"基准已存在：{json_path}（需要覆盖请加 --force）")
    ref_dir.mkdir(parents=True, exist_ok=True)
    height, width = image.shape[:2]
    payload = {
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "device_path": device_path,
        "dictionary": ARUCO_DICT_NAME,
        "width": int(width),
        "height": int(height),
        "frames": result.frames,
        "markers": {
            str(i): {
                "corners": result.corners[i].tolist(),
                "occurrence": f"{result.occurrences[i]}/{result.frames}",
            }
            for i in sorted(result.corners)
        },
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    cv2.imwrite(str(ref_dir / REFERENCE_PNG), cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
    return json_path


@dataclass(frozen=True)
class Reference:
    corners: Corners
    width: int
    height: int
    device_path: str
    created_at: str


def load_reference(ref_dir: Path) -> Reference:
    json_path = Path(ref_dir) / REFERENCE_JSON
    if not json_path.is_file():
        raise ValidationError(f"未找到基准：{json_path}（先执行 piper-suite camera register-ref）")
    data = json.loads(json_path.read_text(encoding="utf-8"))
    corners = {int(k): np.asarray(v["corners"], dtype=np.float32) for k, v in data["markers"].items()}
    missing = _missing(corners, REQUIRED_IDS)
    if missing:
        raise ValidationError(f"基准文件缺少标签 ID：{missing}")
    return Reference(
        corners=corners,
        width=int(data["width"]),
        height=int(data["height"]),
        device_path=str(data.get("device_path", "")),
        created_at=str(data.get("created_at", "")),
    )


@dataclass
class DriftReport:
    status: str
    reason: str = ""
    missing_ids: list[int] = field(default_factory=list)
    per_id_px: dict[int, float] = field(default_factory=dict)
    max_px: float = 0.0
    mean_px: float = 0.0
    dx: float = 0.0
    dy: float = 0.0
    rot_deg: float = 0.0
    scale: float = 1.0

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "reason": self.reason,
            "missing_ids": self.missing_ids,
            "per_id_px": {str(k): round(v, 3) for k, v in self.per_id_px.items()},
            "max_px": round(self.max_px, 3),
            "mean_px": round(self.mean_px, 3),
            "dx": round(self.dx, 3),
            "dy": round(self.dy, 3),
            "rot_deg": round(self.rot_deg, 4),
            "scale": round(self.scale, 5),
        }


def compare_corners(
    reference: Reference,
    current: Corners,
    *,
    warn_px: float = DEFAULT_WARN_PX,
    fail_px: float = DEFAULT_FAIL_PX,
    warn_deg: float = DEFAULT_WARN_DEG,
    fail_deg: float = DEFAULT_FAIL_DEG,
) -> DriftReport:
    """Compare current marker corners against the reference and grade the drift."""
    missing = _missing(current, REQUIRED_IDS)
    if missing:
        return DriftReport(STATUS_FAIL, reason=f"缺少标签 ID {missing}", missing_ids=missing)

    per_id = {
        i: float(np.linalg.norm(current[i].mean(axis=0) - reference.corners[i].mean(axis=0)))
        for i in REQUIRED_IDS
    }
    src = np.concatenate([reference.corners[i] for i in REQUIRED_IDS]).astype(np.float32)
    dst = np.concatenate([current[i] for i in REQUIRED_IDS]).astype(np.float32)
    matrix, _ = cv2.estimateAffinePartial2D(src, dst, method=cv2.LMEDS)
    if matrix is None:
        return DriftReport(STATUS_FAIL, reason="无法拟合相似变换", per_id_px=per_id)
    scale = float(math.hypot(matrix[0, 0], matrix[1, 0]))
    rot = float(math.degrees(math.atan2(matrix[1, 0], matrix[0, 0])))
    centre = np.array([reference.width / 2.0, reference.height / 2.0, 1.0])
    moved = matrix @ centre
    dx, dy = float(moved[0] - centre[0]), float(moved[1] - centre[1])

    max_px = max(per_id.values())
    report = DriftReport(
        STATUS_OK,
        per_id_px=per_id,
        max_px=max_px,
        mean_px=float(np.mean(list(per_id.values()))),
        dx=dx,
        dy=dy,
        rot_deg=rot,
        scale=scale,
    )
    if max_px > fail_px or abs(rot) > fail_deg:
        report.status = STATUS_FAIL
        report.reason = f"偏移超限（max {max_px:.2f}px，旋转 {rot:.2f}°）"
    elif max_px >= warn_px or abs(rot) >= warn_deg:
        report.status = STATUS_WARN
        report.reason = f"存在偏移（max {max_px:.2f}px，旋转 {rot:.2f}°），建议回位"
    return report


def check_drift(
    reference: Reference,
    images: Sequence[np.ndarray],
    **thresholds: float,
) -> DriftReport:
    """Median-combine marker corners over ``images`` and compare with the reference.

    A resolution mismatch raises ``ValidationError``. Every frame must contain all required ids,
    otherwise the report is FAIL and lists the missing ids.
    """
    if not images:
        raise ValidationError("没有可用于偏移检测的相机帧")
    h, w = images[0].shape[:2]
    if (w, h) != (reference.width, reference.height):
        raise ValidationError(f"分辨率与基准不一致：当前 {w}x{h}，基准 {reference.width}x{reference.height}")
    detector = _detector()
    per_frame = [detect_markers(img, detector) for img in images]
    missing = sorted({i for f in per_frame for i in _missing(f, REQUIRED_IDS)})
    if missing:
        return DriftReport(STATUS_FAIL, reason=f"缺少标签 ID {missing}（至少一帧未检测到）", missing_ids=missing)
    current = {
        i: np.median(np.stack([f[i] for f in per_frame]), axis=0).astype(np.float32) for i in REQUIRED_IDS
    }
    return compare_corners(reference, current, **thresholds)


def grab_frames(read_fn: Callable[[], np.ndarray], count: int, *, warmup: int = 5) -> list[np.ndarray]:
    """Discard ``warmup`` frames, then grab ``count`` RGB frames via ``read_fn``."""
    for _ in range(max(warmup, 0)):
        read_fn()
    return [read_fn() for _ in range(count)]


def draw_overlay(rgb: np.ndarray, reference: Reference, report: DriftReport, current: Corners) -> np.ndarray:
    """Return a BGR image with reference quads (green), current quads (red) and the status."""
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    for i, quad in reference.corners.items():
        cv2.polylines(bgr, [quad.astype(np.int32)], True, (0, 255, 0), 1, cv2.LINE_AA)
    for i, quad in current.items():
        cv2.polylines(bgr, [quad.astype(np.int32)], True, (0, 0, 255), 1, cv2.LINE_AA)
        cv2.putText(bgr, str(i), tuple(quad[0].astype(int)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
    color = {STATUS_OK: (0, 200, 0), STATUS_WARN: (0, 200, 255), STATUS_FAIL: (0, 0, 255)}[report.status]
    text = f"{report.status} max={report.max_px:.1f}px rot={report.rot_deg:.2f}deg"
    if report.missing_ids:
        text = f"{report.status} missing ID {report.missing_ids}"
    cv2.putText(bgr, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, color, 2, cv2.LINE_AA)
    return bgr
