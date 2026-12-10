"""OpenCV camera adapter."""

import time
from collections.abc import Callable
from pathlib import Path
import re

import cv2
import numpy as np

from .core import CameraFrame


PREVIEW_TITLE = "Piper: external (left) | wrist (right)"


def compose_preview_frame(frames: dict[str, CameraFrame]) -> np.ndarray:
    """Place the RGB external and wrist images side by side for OpenCV display."""
    rgb = np.concatenate(
        [frames["external"].image, frames["wrist"].image],
        axis=1,
    )
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


class CameraPreview:
    def __init__(
        self,
        show_fn=None,
        wait_key_fn=None,
        close_fn=None,
    ):
        self.title = PREVIEW_TITLE
        self._show_fn = show_fn or cv2.imshow
        self._wait_key_fn = wait_key_fn or cv2.waitKey
        self._close_fn = close_fn or cv2.destroyWindow

    def show(self, frames: dict[str, CameraFrame]) -> None:
        self._show_fn(self.title, compose_preview_frame(frames))
        self._wait_key_fn(1)

    def close(self) -> None:
        try:
            self._close_fn(self.title)
        except cv2.error:
            pass


class OpenCVCamera:
    def __init__(
        self,
        path: str,
        width: int,
        height: int,
        fps: int,
        capture_factory: Callable | None = None,
    ):
        if capture_factory is None:
            capture_factory = lambda device: cv2.VideoCapture(device, cv2.CAP_V4L2)
        self.path = path
        self.expected_shape = (height, width, 3)
        resolved_name = Path(path).resolve(strict=False).name
        match = re.fullmatch(r"video(\d+)", resolved_name)
        device = int(match.group(1)) if match else path
        self.capture = capture_factory(device)
        if not self.capture.isOpened():
            raise RuntimeError(f"failed to open camera: {path}")
        self.capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.capture.set(cv2.CAP_PROP_FPS, fps)

    def read(self, clock=time.time) -> CameraFrame:
        ok, bgr = self.capture.read()
        timestamp = clock()
        if not ok or bgr is None:
            raise RuntimeError(f"failed to read camera: {self.path}")
        if bgr.shape != self.expected_shape:
            raise RuntimeError(
                f"unexpected frame shape from {self.path}: {bgr.shape}, expected {self.expected_shape}"
            )
        return CameraFrame(image=cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), timestamp=timestamp)

    def close(self) -> None:
        self.capture.release()
