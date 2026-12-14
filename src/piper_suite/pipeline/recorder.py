"""Asynchronous background writer for JSONL step logs and side-by-side MP4 video."""

from __future__ import annotations

import json
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2

from piper_suite.hardware.camera import CameraFrame, compose_preview_frame

_STOP = object()


@dataclass(frozen=True)
class _RecordItem:
    row: dict[str, Any] | None
    frames: dict[str, CameraFrame] | None


class AsyncVideoAndLogRecorder:
    """Offloads JSON serialization, RGB->BGR conversion, and MP4 encoding off the control loop."""

    def __init__(
        self,
        *,
        jsonl_path: Path | None = None,
        video_path: Path | None = None,
        video_fps: float = 10.0,
        video_size: tuple[int, int] | None = None,
    ) -> None:
        self.jsonl_path = jsonl_path
        self.video_path = video_path
        self.video_fps = float(video_fps)
        self._video_size = video_size
        self._queue: queue.Queue[object] = queue.Queue()
        self._error: BaseException | None = None
        self._written_rows = 0
        self._written_frames = 0

        self._jsonl_file = (
            jsonl_path.open("w", encoding="utf-8") if jsonl_path is not None else None
        )
        self._writer: Any = None
        if video_path is not None and video_size is not None:
            self._open_writer(video_size)

        self._thread = threading.Thread(target=self._run, name="suite-recorder", daemon=True)
        self._thread.start()

    def _open_writer(self, size_wh: tuple[int, int]) -> None:
        assert self.video_path is not None
        self._writer = cv2.VideoWriter(
            str(self.video_path),
            cv2.VideoWriter_fourcc(*"mp4v"),
            self.video_fps,
            size_wh,
        )
        if not self._writer.isOpened():
            raise RuntimeError(f"无法打开视频文件进行录制：{self.video_path}")

    @property
    def written_rows(self) -> int:
        return self._written_rows

    @property
    def written_frames(self) -> int:
        return self._written_frames

    def submit(
        self,
        row: dict[str, Any] | None = None,
        *,
        frames: dict[str, CameraFrame] | None = None,
    ) -> None:
        """Enqueue one step log and/or camera frame pair without blocking on I/O."""
        if self._error is not None:
            raise RuntimeError(f"后台录制线程失败：{self._error}") from self._error
        copied_frames = None
        if frames is not None and self.video_path is not None:
            copied_frames = {
                name: CameraFrame(
                    image=frame.image.copy(),
                    timestamp=frame.timestamp,
                    seq=frame.seq,
                )
                for name, frame in frames.items()
            }
        self._queue.put(_RecordItem(row=row, frames=copied_frames))

    def _run(self) -> None:
        try:
            while True:
                item = self._queue.get()
                if item is _STOP:
                    self._queue.task_done()
                    break
                assert isinstance(item, _RecordItem)
                if item.row is not None and self._jsonl_file is not None:
                    self._jsonl_file.write(json.dumps(item.row, ensure_ascii=False) + "\n")
                    self._written_rows += 1
                if item.frames is not None and self.video_path is not None:
                    bgr = compose_preview_frame(item.frames)
                    if self._writer is None:
                        h, w = bgr.shape[:2]
                        self._open_writer((w, h))
                    self._writer.write(bgr)
                    self._written_frames += 1
                self._queue.task_done()
        except BaseException as exc:  # noqa: BLE001
            self._error = exc

    def close(self) -> None:
        """Flush queued items and close file/video handles cleanly."""
        self._queue.put(_STOP)
        self._thread.join(timeout=10.0)
        if self._writer is not None:
            self._writer.release()
            self._writer = None
        if self._jsonl_file is not None:
            self._jsonl_file.flush()
            self._jsonl_file.close()
            self._jsonl_file = None
        if self._error is not None:
            raise RuntimeError(f"后台录制线程失败：{self._error}") from self._error
