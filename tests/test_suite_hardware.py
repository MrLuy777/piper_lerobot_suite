"""Offline unit tests for piper_suite.hardware (safety, can, camera, check, pose)."""

from __future__ import annotations

import math
import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import cv2
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from piper_suite.config.machine import CameraConfig
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.camera import (
    CameraFrame,
    OpenCVCamera,
    ThreadedCameraGrabber,
    check_camera_skew,
    compose_preview_frame,
)
from piper_suite.hardware.can import PiperConnection
from piper_suite.hardware.check import (
    check_arm_state,
    check_cameras_only,
    check_can_link,
    check_system_tools,
)
from piper_suite.hardware.pose import (
    check_pose_limits,
    goto_pose,
    hold_pose,
    parse_target_text,
    release_pose,
    show_pose,
    target_from_dataset,
)
from piper_suite.hardware.safety import (
    GripperThrottle,
    action_statistics,
    adaptive_speed,
    clamp_limits,
    effective_joint_step,
    envelope_from_stats,
    intersect_limits,
    limit_step,
)
from piper_suite.specs import STATE_KEY


def _make_mock_arm(
    *,
    state_deg=(0.0, 45.0, -45.0, 0.0, 10.0, 0.0),
    gripper_mm=30.0,
    gripper_mode=0,
    hz=200.0,
    age_s=0.005,
    err_code=0,
    enabled=False,
):
    now = time.time() - age_s
    arm = MagicMock()
    arm.GetArmJointMsgs.return_value = SimpleNamespace(
        joint_state=SimpleNamespace(**{f"joint_{i + 1}": deg * 1000.0 for i, deg in enumerate(state_deg)}),
        time_stamp=now,
        Hz=hz,
    )
    arm.GetArmJointCtrl.return_value = SimpleNamespace(
        joint_ctrl=SimpleNamespace(**{f"joint_{i + 1}": deg * 1000.0 for i, deg in enumerate(state_deg)}),
        time_stamp=now,
        Hz=hz,
    )
    arm.GetArmGripperMsgs_V3.return_value = SimpleNamespace(
        gripper_state=SimpleNamespace(grippers_val=gripper_mm * 1000.0, mode=gripper_mode),
        time_stamp=now,
        Hz=hz,
    )
    arm.GetArmGripperCtrl_V3.return_value = SimpleNamespace(
        gripper_ctrl=SimpleNamespace(grippers_val=gripper_mm * 1000.0, status_code=1),
        time_stamp=now,
        Hz=hz,
    )
    arm.GetArmStatus.return_value = SimpleNamespace(
        arm_status=SimpleNamespace(err_code=err_code, ctrl_mode=1, motion_status=0)
    )
    arm._enabled = enabled
    arm.GetArmEnableStatus.side_effect = lambda: [arm._enabled] * 6
    arm.EnablePiper.side_effect = lambda: setattr(arm, "_enabled", True)
    arm.DisablePiper.side_effect = lambda: setattr(arm, "_enabled", False)
    return arm


def test_safety_module_has_no_heavy_imports() -> None:
    code = (
        "import sys; import piper_suite.hardware.safety; "
        "heavy = {'torch', 'lerobot', 'cv2', 'piper_sdk'}; "
        "loaded = sorted(heavy & set(sys.modules)); "
        "assert not loaded, f'unexpected heavy imports: {loaded}'"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stderr


def test_safety_envelope_clamp_step_and_speed() -> None:
    stats = {
        "action": {
            "min": [-0.5, 0.2, -1.5, -0.5, -0.5, -0.5, 0.01],
            "max": [0.5, 1.5, -0.2, 0.5, 0.5, 0.5, 0.05],
        }
    }
    env = envelope_from_stats(stats)
    limits = intersect_limits(env)
    clamped, hits = clamp_limits([1.2, 0.5, -0.5, 0.0, 0.0, 0.0, 0.1], limits)
    assert hits == 2
    assert clamped[0] == pytest.approx(0.55)
    assert clamped[6] == pytest.approx(0.055)

    limited, step_hits = limit_step([0.3, 0.0, 0.0, 0.0, 0.0, 0.0, 0.03], [0.0] * 7)
    assert step_hits == 2
    assert limited[0] == pytest.approx(0.05)
    assert limited[6] == pytest.approx(0.01)

    assert adaptive_speed(0.003, 1.0 / 30.0) == 3
    assert adaptive_speed(0.05, 1.0 / 30.0) == 50

    assert effective_joint_step([0.05] + [0.0] * 6, [0.0] * 7) == pytest.approx(0.05)
    assert effective_joint_step([0.05] + [0.0] * 6, [0.05] * 7, [-0.25] + [0.0] * 6) == pytest.approx(0.30)


def test_safety_rejects_disjoint_envelope() -> None:
    bad_env = [(5.0, 6.0)] + [(0.0, 0.1)] * 6
    with pytest.raises(ValidationError, match="不相交"):
        intersect_limits(bad_env)


def test_gripper_throttle_state_machine() -> None:
    throttle = GripperThrottle(deadband_m=0.001, min_interval_s=0.3, max_step_m=0.01)
    assert throttle.next_command(0.05, 1.0) == pytest.approx(0.05)
    # Within deadband -> suppressed
    assert throttle.next_command(0.0504, 2.0) is None
    # Outside deadband, within interval -> suppressed
    assert throttle.next_command(0.02, 1.1) is None
    # Outside deadband and interval elapsed -> capped to max_step_m
    assert throttle.next_command(0.02, 1.35) == pytest.approx(0.04)

    throttle.disabled = True
    assert throttle.next_command(0.01, 5.0) is None
    throttle.disabled = False
    throttle.reset()
    assert throttle.next_command(0.03, 6.0) == pytest.approx(0.03)


def test_action_statistics_reports_bounds_and_band() -> None:
    rows = [[0.0] * 6 + [0.02], [0.5] * 6 + [0.06]]
    band = {"q01": [-0.1] * 7, "q99": [0.4] * 6 + [0.05]}
    summary = action_statistics(rows, band)
    assert summary["steps"] == 2
    assert summary["outside_q01_q99"] == [1, 1, 1, 1, 1, 1, 1]


def test_can_connection_is_readonly_and_enforces_gripper_width_mode() -> None:
    arm = _make_mock_arm(gripper_mode=0)
    with PiperConnection("can0", interface_factory=lambda can_name: arm) as conn:
        arm.ConnectPort.assert_called_once_with(piper_init=False)
        frame = conn.read_frame()
        assert len(frame.state_joints) == 6
        assert arm.EnablePiper.call_count == 0
        assert arm.ModeCtrl.call_count == 0

    bad_arm = _make_mock_arm(gripper_mode=1)
    with (
        PiperConnection("can0", interface_factory=lambda can_name: bad_arm) as conn,
        pytest.raises(RuntimeFailure, match="非宽度模式"),
    ):
        conn.read_frame()


def test_can_safe_enable_aligns_before_enabling() -> None:
    call_order: list[str] = []
    arm = _make_mock_arm(enabled=False)
    arm.JointCtrl.side_effect = lambda *a: call_order.append("JointCtrl")
    arm.GripperCtrl.side_effect = lambda *a: call_order.append("GripperCtrl")
    arm.EnablePiper.side_effect = lambda: (call_order.append("EnablePiper"), setattr(arm, "_enabled", True))

    with PiperConnection("can0", interface_factory=lambda can_name: arm) as conn:
        conn.safe_enable(sleep=lambda _: None)

    assert call_order.index("JointCtrl") < call_order.index("EnablePiper")
    assert call_order.index("GripperCtrl") < call_order.index("EnablePiper")


def test_opencv_camera_applies_fourcc_buffer_and_heterogeneous_shape() -> None:
    fake_cap = MagicMock()
    fake_cap.isOpened.return_value = True
    bgr = np.zeros((720, 1280, 3), dtype=np.uint8)
    bgr[:, :, 2] = 200  # BGR red channel
    fake_cap.read.return_value = (True, bgr)

    seen_device = None

    def factory(dev):
        nonlocal seen_device
        seen_device = dev
        return fake_cap

    cam = OpenCVCamera(
        "/dev/video3",
        1280,
        720,
        30,
        fourcc="mjpg",
        buffer_size=2,
        capture_factory=factory,
    )
    assert seen_device == 3
    fake_cap.set.assert_any_call(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    fake_cap.set.assert_any_call(cv2.CAP_PROP_BUFFERSIZE, 2)
    frame = cam.read(clock=lambda: 123.0)
    assert frame.image[0, 0, 0] == 200  # converted to RGB
    assert frame.timestamp == 123.0


def test_threaded_grabber_detects_stall_and_skew() -> None:
    class SlowCam:
        def __init__(self) -> None:
            self.calls = 0

        def read(self):
            self.calls += 1
            if self.calls >= 2:
                time.sleep(0.3)
            return CameraFrame(image=np.zeros((10, 10, 3), dtype=np.uint8), timestamp=time.time())

        def close(self):
            pass

    grabber = ThreadedCameraGrabber("ext", SlowCam(), fps=30)
    grabber.start()
    try:
        first = grabber.latest(timeout_s=1.0)
        assert first.seq >= 1
        time.sleep(0.15)
        with pytest.raises(RuntimeFailure, match="卡死"):
            grabber.latest(timeout_s=0.1, max_stale_s=0.05)
    finally:
        grabber.close()

    f1 = CameraFrame(np.zeros((480, 640, 3), dtype=np.uint8), timestamp=10.0)
    f2 = CameraFrame(np.zeros((720, 1280, 3), dtype=np.uint8), timestamp=10.02)
    assert check_camera_skew({"external": f1, "wrist": f2}, max_skew_s=0.08) == pytest.approx(0.02)
    preview = compose_preview_frame({"external": f1, "wrist": f2})
    assert preview.shape == (720, 1920, 3)

    f3 = CameraFrame(np.zeros((480, 640, 3), dtype=np.uint8), timestamp=10.2)
    with pytest.raises(RuntimeFailure, match="偏斜超限"):
        check_camera_skew({"external": f1, "wrist": f3}, max_skew_s=0.08)


def test_hardware_check_tools_can_arm_and_cameras_only() -> None:
    tools_report = check_system_tools(
        which_fn=lambda name: f"/usr/bin/{name}" if name != "candump" else None
    )
    assert not tools_report.passed
    assert tools_report.failures == 1

    fake_ip = SimpleNamespace(
        returncode=0,
        stdout="3: can0: <NOARP,UP,LOWER_UP> mtu 16 state UP\n    can state ERROR-ACTIVE bitrate 1000000\n",
        stderr="",
    )
    can_report = check_can_link("can0", which_fn=lambda _: "/sbin/ip", run_fn=lambda *a, **kw: fake_ip)
    assert can_report.passed

    arm = _make_mock_arm(hz=200.0, gripper_mode=0, err_code=0)
    with PiperConnection("can0", interface_factory=lambda can_name: arm) as conn:
        arm_report = check_arm_state(conn)
        assert arm_report.passed

    class FakeCam:
        def __init__(self, cfg: CameraConfig) -> None:
            self.cfg = cfg
            self.t = 100.0

        def read(self) -> CameraFrame:
            self.t += 0.033
            return CameraFrame(
                image=np.zeros((self.cfg.height, self.cfg.width, 3), dtype=np.uint8),
                timestamp=self.t,
            )

        def close(self) -> None:
            pass

    ext_cfg = CameraConfig("/dev/video0", 640, 480, 30, fourcc="MJPG", buffer_size=1)
    wri_cfg = CameraConfig("/dev/video2", 1280, 720, 30, fourcc="MJPG", buffer_size=1)
    cam_report = check_cameras_only(ext_cfg, wri_cfg, samples=4, camera_factory=FakeCam)
    assert cam_report.passed
    assert cam_report.metrics["max_skew_s"] == 0.0

    class ColdSkewCam:
        def __init__(self, cfg: CameraConfig) -> None:
            self.cfg = cfg
            self.calls = 0

        def read(self) -> CameraFrame:
            self.calls += 1
            # Cold-start frame 1 has 0.25 s skew between cameras; subsequent frames align.
            offset = 0.25 if (self.calls == 1 and "video2" in self.cfg.path) else 0.0
            ts = 200.0 + self.calls * 0.033 + offset
            return CameraFrame(
                image=np.zeros((self.cfg.height, self.cfg.width, 3), dtype=np.uint8),
                timestamp=ts,
            )

        def close(self) -> None:
            pass

    warmed_report = check_cameras_only(ext_cfg, wri_cfg, samples=4, camera_factory=ColdSkewCam)
    assert warmed_report.passed
    assert warmed_report.metrics["max_skew_s"] == 0.0


def test_pose_target_from_dataset_show_goto_release_hold(tmp_path) -> None:
    ds_root = tmp_path / "ds"
    chunk_dir = ds_root / "data" / "chunk-000"
    chunk_dir.mkdir(parents=True)
    table = pa.table(
        {
            STATE_KEY: [
                [0.0, math.radians(45.0), math.radians(-45.0), 0.0, 0.0, 0.0, 0.04],
                [0.5, 0.5, -0.5, 0.0, 0.0, 0.0, 0.02],
            ],
            "episode_index": [0, 0],
            "frame_index": [0, 1],
        }
    )
    pq.write_table(table, chunk_dir / "file-000.parquet")

    deg, grip_mm = target_from_dataset(ds_root)
    assert deg[1] == pytest.approx(45.0)
    assert grip_mm == pytest.approx(40.0)

    parsed_deg, parsed_grip = parse_target_text("0,45,-45,0,10,0,30")
    assert check_pose_limits(parsed_deg, parsed_grip) == []

    arm = _make_mock_arm(state_deg=parsed_deg, gripper_mm=parsed_grip, enabled=True)
    with PiperConnection("can0", interface_factory=lambda can_name: arm) as conn:
        shown = show_pose(conn, target=(parsed_deg, parsed_grip), tol_deg=5.0)
        assert shown.within_tol is True

        # goto reaches target immediately because mock feedback == target
        res = goto_pose(conn, parsed_deg, parsed_grip, speed=10, sleep=lambda _: None)
        assert res.within_tol is True

        release_pose(conn, sleep=lambda _: None)
        assert arm._enabled is False

        hold_pose(conn, sleep=lambda _: None)
        assert arm._enabled is True


def test_live_preview_refreshes_without_sample_capture():
    import time as _t

    import numpy as _np

    from piper_suite.hardware.camera import CameraFrame, LivePreview

    class _G:
        def __init__(self):
            import threading

            self._lock = threading.Lock()
            self._frame = CameraFrame(_np.zeros((48, 64, 3), _np.uint8), _t.time(), 1)

    shown = []
    lp = LivePreview(
        {"external": _G(), "wrist": _G()},
        fps=100,
        show_fn=lambda t, img: shown.append(img.shape),
        wait_key_fn=lambda ms: _t.sleep(0.005),
        close_fn=lambda t: None,
    )
    lp.status = "READY"
    lp.start()
    _t.sleep(0.1)
    lp.close()
    assert len(shown) >= 2 and shown[0] == (48, 128, 3) and lp.error is None
