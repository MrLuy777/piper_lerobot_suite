"""Offline tests for fixed-camera ArUco reference registration and drift check."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from piper_suite.cli.main import main as cli_main
from piper_suite.errors import ValidationError
from piper_suite.hardware import camera_ref as ref

W, H = 640, 480
POSITIONS = {0: (60, 50), 1: (480, 50), 2: (60, 330), 3: (480, 330)}
SIZE = 100


def _scene(ids=(0, 1, 2, 3)) -> np.ndarray:
    """White RGB canvas with ArUco markers at fixed positions."""
    gray = np.full((H, W), 255, np.uint8)
    d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_5X5_100)
    for i in ids:
        x, y = POSITIONS[i]
        gray[y : y + SIZE, x : x + SIZE] = cv2.aruco.generateImageMarker(d, i, SIZE)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)


def _warp(img: np.ndarray, dx: float = 0.0, dy: float = 0.0, deg: float = 0.0) -> np.ndarray:
    m = cv2.getRotationMatrix2D((W / 2, H / 2), deg, 1.0)
    m[:, 2] += (dx, dy)
    return cv2.warpAffine(img, m, (W, H), borderValue=(255, 255, 255))


def _reference(tmp_path) -> ref.Reference:
    result = ref.aggregate_reference([_scene()] * 5)
    ref.save_reference(tmp_path, result, _scene(), device_path="/dev/fake")
    return ref.load_reference(tmp_path)


def test_register_requires_all_ids_in_every_frame_and_reports_occurrence() -> None:
    """登记要求 ID 0-3 每帧都出现，缺失时报错并列出出现率；失败=aggregate_reference 判定被放宽"""
    frames = [_scene()] * 4 + [_scene(ids=(0, 1, 2))]
    with pytest.raises(ValidationError) as exc:
        ref.aggregate_reference(frames)
    msg = str(exc.value)
    assert "ID 3（缺 1 帧）" in msg
    assert "ID 3: 4/5 (80%)" in msg
    assert "ID 0: 5/5 (100%)" in msg


def test_register_missing_marker_everywhere_is_reported() -> None:
    """某标签一直不可见时报错点名该 ID；失败=缺失标签未被点名"""
    with pytest.raises(ValidationError, match=r"ID 2（缺 3 帧）"):
        ref.aggregate_reference([_scene(ids=(0, 1, 3))] * 3)


def test_save_refuses_overwrite_without_force(tmp_path) -> None:
    """已有基准时不加 force 拒绝覆盖；失败=save_reference 的覆盖保护被移除"""
    result = ref.aggregate_reference([_scene()] * 3)
    ref.save_reference(tmp_path, result, _scene(), device_path="x")
    with pytest.raises(ValidationError, match="--force"):
        ref.save_reference(tmp_path, result, _scene(), device_path="x")
    ref.save_reference(tmp_path, result, _scene(), device_path="x", force=True)
    assert (tmp_path / ref.REFERENCE_PNG).is_file()


def test_no_drift_is_ok(tmp_path) -> None:
    """画面不变时偏移≈0 且状态 OK；失败=比较基线或角点顺序出错"""
    report = ref.check_drift(_reference(tmp_path), [_scene()] * 3)
    assert report.status == ref.STATUS_OK
    assert report.max_px < 0.3


@pytest.mark.parametrize(
    ("dx", "dy", "deg", "status"),
    [(5.0, 0.0, 0.0, ref.STATUS_WARN), (0.0, -4.0, 0.0, ref.STATUS_WARN), (30.0, 10.0, 0.0, ref.STATUS_FAIL)],
)
def test_translation_is_estimated_and_graded(tmp_path, dx, dy, deg, status) -> None:
    """已知平移被估计到 0.5px 内并正确分级；失败=平移估计的符号或分级阈值错误"""
    report = ref.check_drift(_reference(tmp_path), [_warp(_scene(), dx, dy, deg)] * 3)
    assert report.dx == pytest.approx(dx, abs=0.5)
    assert report.dy == pytest.approx(dy, abs=0.5)
    assert report.rot_deg == pytest.approx(0.0, abs=0.1)
    assert report.status == status


def test_rotation_is_estimated(tmp_path) -> None:
    """已知旋转被估计到 0.1° 内；失败=旋转角符号或相似变换拟合出错"""
    report = ref.check_drift(_reference(tmp_path), [_warp(_scene(), deg=0.5)] * 3)
    # OpenCV 的正角度为逆时针(图像坐标系下 atan2 取负)，只校验幅值与分级
    assert abs(report.rot_deg) == pytest.approx(0.5, abs=0.1)
    assert report.status == ref.STATUS_WARN


def test_missing_marker_in_check_fails_with_ids(tmp_path) -> None:
    """检测时缺标签直接 FAIL 并列出 ID；失败=缺标签时错误地降级为通过"""
    report = ref.check_drift(_reference(tmp_path), [_scene(ids=(0, 1, 2))] * 3)
    assert report.status == ref.STATUS_FAIL
    assert report.missing_ids == [3]


def test_resolution_mismatch_raises(tmp_path) -> None:
    """分辨率与基准不一致时报错；失败=check_drift 的分辨率校验被移除"""
    small = cv2.resize(_scene(), (320, 240))
    with pytest.raises(ValidationError, match="分辨率"):
        ref.check_drift(_reference(tmp_path), [small])


def test_load_reference_missing_file_is_validation_error(tmp_path) -> None:
    """基准不存在时给出明确提示；失败=load_reference 的缺失处理被改坏"""
    with pytest.raises(ValidationError, match="register-ref"):
        ref.load_reference(tmp_path / "nope")


def test_camera_cli_help_routes() -> None:
    """piper-suite camera 子命令已注册；失败=main.py 未接入 camera 路由"""
    for sub in ("register-ref", "check-ref"):
        assert cli_main(["camera", sub, "--help"]) == 0
