"""OpenCV camera driver, async grabber with stall detection, and skew validation."""

from __future__ import annotations

import concurrent.futures
import contextlib
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from piper_suite.config.machine import CameraConfig
from piper_suite.errors import RuntimeFailure

PREVIEW_TITLE = "Piper: external (left) | wrist (right)"
DEFAULT_MAX_CAMERA_SKEW_S = 0.08


@dataclass(frozen=True)
class CameraFrame:
    """Single captured RGB frame with host capture timestamp and sequence id."""

    image: np.ndarray
    timestamp: float
    seq: int = 0


def compose_preview_frame(frames: dict[str, CameraFrame]) -> np.ndarray:
    """Place external (left) and wrist (right) RGB frames side-by-side in BGR."""
    ext = frames["external"].image
    wri = frames["wrist"].image
    if ext.shape[0] != wri.shape[0]:
        target_h = max(ext.shape[0], wri.shape[0])
        if ext.shape[0] != target_h:
            pad = np.zeros((target_h - ext.shape[0], ext.shape[1], 3), dtype=ext.dtype)
            ext = np.concatenate([ext, pad], axis=0)
        if wri.shape[0] != target_h:
            pad = np.zeros((target_h - wri.shape[0], wri.shape[1], 3), dtype=wri.dtype)
            wri = np.concatenate([wri, pad], axis=0)
    rgb = np.concatenate([ext, wri], axis=1)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def display_available() -> bool:
    """True when a GUI display is reachable (X11/Wayland) and OpenCV has GUI support."""
    import os

    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return False
    info = cv2.getBuildInformation()
    for line in info.splitlines():
        if line.strip().startswith(("GTK+:", "QT:", "Cocoa:", "Win32 UI:")) and "YES" in line:
            return True
    return False


class LivePreview:
    """Continuous preview driven by camera grabbers on a dedicated GUI thread.

    Unlike a per-sample imshow (frozen while the operator waits), this keeps the
    window live while waiting for the operator (reset / confirm-save prompts). All HighGUI
    calls stay on its own thread; any GUI failure disables the preview without affecting
    recording. ``status`` is a free-form string overlaid on the frame.
    """

    def __init__(
        self,
        grabbers: dict[str, ThreadedCameraGrabber],
        *,
        fps: float = 30.0,
        show_fn=None,
        wait_key_fn=None,
        close_fn=None,
    ) -> None:
        self.title = PREVIEW_TITLE
        self.status = ""
        self.error: str | None = None
        self._grabbers = grabbers
        self._period = 1.0 / max(float(fps), 1.0)
        self._show_fn = show_fn or cv2.imshow
        self._wait_key_fn = wait_key_fn or cv2.waitKey
        self._close_fn = close_fn or cv2.destroyWindow
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="camera-preview", daemon=True)
        self._thread.start()

    def _snapshot(self) -> dict[str, CameraFrame] | None:
        frames: dict[str, CameraFrame] = {}
        for name, grabber in self._grabbers.items():
            with grabber._lock:
                if grabber._frame is None:
                    return None
                frames[name] = grabber._frame
        return frames if {"external", "wrist"} <= frames.keys() else None

    def render(self, frames: dict[str, CameraFrame]) -> np.ndarray:
        bgr = compose_preview_frame(frames)
        age = time.time() - min(f.timestamp for f in frames.values())
        text = f"{self.status}  age={age * 1000:.0f}ms" if self.status else f"age={age * 1000:.0f}ms"
        cv2.putText(bgr, text, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 0), 4)
        cv2.putText(bgr, text, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
        return bgr

    def _run(self) -> None:
        try:
            while not self._stop.is_set():
                frames = self._snapshot()
                if frames is not None:
                    self._show_fn(self.title, self.render(frames))
                self._wait_key_fn(max(int(self._period * 1000), 1))
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
        finally:
            with contextlib.suppress(Exception):
                self._close_fn(self.title)

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def _resolve_device_target(path: str) -> int | str:
    resolved_name = Path(path).resolve(strict=False).name
    match = re.fullmatch(r"video(\d+)", resolved_name)
    return int(match.group(1)) if match else path


class OpenCVCamera:
    """V4L2/OpenCV camera supporting independent resolution, fps, FourCC, and buffer size."""

    def __init__(
        self,
        path: str,
        width: int,
        height: int,
        fps: int,
        *,
        fourcc: str | None = None,
        buffer_size: int | None = 1,
        capture_factory: Callable | None = None,
    ) -> None:
        if capture_factory is None:
            capture_factory = lambda device: cv2.VideoCapture(device, cv2.CAP_V4L2)
        self.path = path
        self.width = int(width)
        self.height = int(height)
        self.fps = int(fps)
        self.fourcc = fourcc.upper() if fourcc else None
        self.buffer_size = buffer_size
        self.expected_shape = (self.height, self.width, 3)

        device = _resolve_device_target(path)
        self.capture = capture_factory(device)
        if not self.capture.isOpened():
            raise RuntimeFailure(f"打开相机失败：{path}")

        if self.fourcc:
            self.capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*self.fourcc))
        if self.buffer_size is not None and hasattr(cv2, "CAP_PROP_BUFFERSIZE"):
            self.capture.set(cv2.CAP_PROP_BUFFERSIZE, int(self.buffer_size))
        self.capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        self.capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        self.capture.set(cv2.CAP_PROP_FPS, self.fps)
        self._seq = 0

    @classmethod
    def from_config(
        cls,
        cfg: CameraConfig,
        *,
        capture_factory: Callable | None = None,
    ) -> OpenCVCamera:
        return cls(
            path=cfg.path,
            width=cfg.width,
            height=cfg.height,
            fps=cfg.fps,
            fourcc=cfg.fourcc,
            buffer_size=cfg.buffer_size,
            capture_factory=capture_factory,
        )

    def read(self, clock: Callable[[], float] = time.time) -> CameraFrame:
        ok, bgr = self.capture.read()
        timestamp = clock()
        if not ok or bgr is None:
            raise RuntimeFailure(f"相机读取失败：{self.path}")
        if bgr.shape != self.expected_shape:
            raise RuntimeFailure(
                f"相机 {self.path} 图像形状为 {bgr.shape}，预期 {self.expected_shape}"
            )
        self._seq += 1
        return CameraFrame(
            image=cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB),
            timestamp=timestamp,
            seq=self._seq,
        )

    def close(self) -> None:
        self.capture.release()


class ThreadedCameraGrabber:
    """Background camera capture thread with liveness and frame-stall detection."""

    def __init__(
        self,
        name: str,
        camera,
        fps: float,
        *,
        mono: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.camera = camera
        self.period = 1.0 / max(float(fps), 1.0)
        self._mono = mono
        self.frames = 0
        self._lock = threading.Lock()
        self._frame: CameraFrame | None = None
        self._last_frame_mono: float | None = None
        self._error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._run,
            name=f"camera-{self.name}",
            daemon=True,
        )
        self._thread.start()

    def _run(self) -> None:
        next_tick = self._mono()
        while not self._stop.is_set():
            try:
                frame = self.camera.read()
            except Exception as exc:  # noqa: BLE001
                with self._lock:
                    self._error = str(exc)
                return
            with self._lock:
                self.frames += 1
                self._frame = CameraFrame(
                    image=frame.image,
                    timestamp=frame.timestamp,
                    seq=self.frames,
                )
                self._last_frame_mono = self._mono()
            next_tick += self.period
            delay = next_tick - self._mono()
            if delay > 0:
                self._stop.wait(delay)
            else:
                next_tick = self._mono()

    def latest(self, timeout_s: float = 1.0, *, max_stale_s: float | None = None) -> CameraFrame:
        """Return latest captured frame, failing on thread error or stalled stream."""
        deadline = self._mono() + max(timeout_s, 0.0)
        while self._mono() <= deadline:
            with self._lock:
                if self._error is not None:
                    raise RuntimeFailure(f"相机 {self.name} 读取失败：{self._error}")
                if self._frame is not None:
                    if (
                        max_stale_s is not None
                        and self._last_frame_mono is not None
                        and (self._mono() - self._last_frame_mono) > max_stale_s
                    ):
                        age = self._mono() - self._last_frame_mono
                        raise RuntimeFailure(
                            f"相机 {self.name} 抓帧卡死：{age:.3f} s 未更新（seq={self.frames}）"
                        )
                    return self._frame
                if self._thread is not None and not self._thread.is_alive():
                    raise RuntimeFailure(f"相机 {self.name} 抓帧线程已意外退出")
            time.sleep(0.01)
        raise RuntimeFailure(f"相机 {self.name} {timeout_s:g} s 内没有新帧")

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def read_cameras_parallel(
    cameras: dict[str, object],
    pool: concurrent.futures.ThreadPoolExecutor,
) -> dict[str, CameraFrame]:
    """Read one frame from each camera concurrently via ``pool``."""
    futs = {name: pool.submit(cam.read) for name, cam in cameras.items()}
    return {name: fut.result() for name, fut in futs.items()}


def warmup_cameras(
    cameras: dict[str, object],
    pool: concurrent.futures.ThreadPoolExecutor,
    rounds: int = 2,
) -> None:
    """Drain initial cold-start/buffered frames concurrently before timed capture."""
    for _ in range(max(int(rounds), 0)):
        read_cameras_parallel(cameras, pool)


def check_camera_skew(
    frames: dict[str, CameraFrame],
    *,
    max_skew_s: float = DEFAULT_MAX_CAMERA_SKEW_S,
) -> float:
    """Validate that all cameras exist in ``frames`` and timestamp skew <= ``max_skew_s``."""
    if not frames:
        raise RuntimeFailure("没有可用相机帧")
    timestamps = [frame.timestamp for frame in frames.values()]
    skew = max(timestamps) - min(timestamps)
    if skew > max_skew_s:
        raise RuntimeFailure(f"双相机时间偏斜超限：{skew:.3f} s > {max_skew_s:.3f} s")
    return float(skew)
