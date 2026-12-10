"""vendored 采集器（src/piper_collect）的单元与集成回归。

覆盖只读契约、主从读取分流、同步规则、相机、数据集落盘与 CLI 行为；
失败说明采集器实现或数据契约被改坏。逐条判定见 docs/01_数据采集/03_正式采集.md 的「验收」。
"""

import math
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

import piper_collect.core as core
import piper_collect.camera as camera_module
import piper_collect.dataset as dataset_module
import piper_collect.cli as cli_module
import piper_collect.check as check_module


def arm_message(values, timestamp, hz=50.0, field="joint_state"):
    joints = SimpleNamespace(**{f"joint_{index + 1}": value for index, value in enumerate(values)})
    return SimpleNamespace(**{field: joints, "time_stamp": timestamp, "Hz": hz})


def gripper_message(value, timestamp, hz=50.0, field="gripper_state"):
    gripper = SimpleNamespace(grippers_angle=value)
    return SimpleNamespace(**{field: gripper, "time_stamp": timestamp, "Hz": hz})


class TestUnits(unittest.TestCase):
    def test_raw_arm_to_si_converts_millidegrees_and_micrometres(self):
        """mdeg→rad、μm→m、float32；失败=单位换算错，整批数据报废。"""
        raw_arm_to_si = getattr(core, "raw_arm_to_si", None)
        self.assertTrue(callable(raw_arm_to_si), "raw_arm_to_si must be implemented")

        actual = raw_arm_to_si([0, 90_000, -90_000, 180_000, -180_000, 45_000], 50_000)
        expected = np.array([0, math.pi / 2, -math.pi / 2, math.pi, -math.pi, math.pi / 4, 0.05])
        np.testing.assert_allclose(actual, expected, rtol=1e-6)
        self.assertEqual(actual.dtype, np.float32)


class TestReadOnlySource(unittest.TestCase):
    def test_connect_disables_sdk_initialization_and_never_sends_commands(self):
        """只读契约：ConnectPort(piper_init=False) 且禁止使能/写指令；失败=可能动量产臂。"""
        class TrapInterface:
            def __init__(self, **kwargs):
                self.constructor_kwargs = kwargs
                self.connect_kwargs = None

            def ConnectPort(self, **kwargs):
                self.connect_kwargs = kwargs

            def DisconnectPort(self):
                pass

            def __getattr__(self, name):
                if name in {"EnablePiper", "MasterSlaveConfig", "JointCtrl", "GripperCtrl", "MotionCtrl_2"}:
                    raise AssertionError(f"write method accessed: {name}")
                raise AttributeError(name)

        source_class = getattr(core, "PiperReadOnlySource", None)
        self.assertTrue(callable(source_class), "PiperReadOnlySource must be implemented")
        source = source_class("can0", interface_factory=TrapInterface)
        source.connect()

        self.assertEqual(source.interface.constructor_kwargs["can_name"], "can0")
        self.assertEqual(source.interface.connect_kwargs, {"piper_init": False})

    def test_read_separates_follower_feedback_from_leader_control(self):
        """state 取从臂反馈、action 取主臂控制帧；失败=主从读混或 state/action 互换。"""
        class ReadInterface:
            def __init__(self, **_kwargs):
                pass

            def GetArmJointMsgs(self):
                return arm_message([1, 2, 3, 4, 5, 6], 10.0)

            def GetArmGripperMsgs(self):
                return gripper_message(7, 10.1)

            def GetArmJointCtrl(self):
                return arm_message([11, 12, 13, 14, 15, 16], 10.2, field="joint_ctrl")

            def GetArmGripperCtrl(self):
                return gripper_message(17, 10.3, field="gripper_ctrl")

        source = core.PiperReadOnlySource("can0", interface_factory=ReadInterface)
        self.assertTrue(callable(getattr(source, "read", None)), "read must be implemented")
        frame = source.read()

        self.assertEqual(frame.state_joints, [1, 2, 3, 4, 5, 6])
        self.assertEqual(frame.state_gripper, 7)
        self.assertEqual(frame.action_joints, [11, 12, 13, 14, 15, 16])
        self.assertEqual(frame.action_gripper, 17)
        self.assertEqual(
            [frame.state_joint_timestamp, frame.state_gripper_timestamp,
             frame.action_joint_timestamp, frame.action_gripper_timestamp],
            [10.0, 10.1, 10.2, 10.3],
        )


class TestSynchronizer(unittest.TestCase):
    def test_builds_state_action_images_and_timing(self):
        """age = host − 各流时间戳；失败=时间基准错，stale 判定与时间轴一起错。"""
        synchronizer_class = getattr(core, "SampleSynchronizer", None)
        self.assertTrue(callable(synchronizer_class), "SampleSynchronizer must be implemented")
        sync = synchronizer_class(max_stream_age_s=0.2, max_camera_skew_s=0.08)
        arm = core.RawArmFrame(
            state_joints=[0, 1_000, 2_000, 3_000, 4_000, 5_000],
            state_gripper=40_000,
            action_joints=[10_000, 11_000, 12_000, 13_000, 14_000, 15_000],
            action_gripper=50_000,
            state_joint_timestamp=100.00,
            state_gripper_timestamp=100.01,
            action_joint_timestamp=100.02,
            action_gripper_timestamp=100.03,
            state_joint_hz=50.0,
            state_gripper_hz=50.0,
            action_joint_hz=50.0,
            action_gripper_hz=50.0,
        )
        image = np.zeros((4, 6, 3), dtype=np.uint8)
        camera_frame_class = getattr(core, "CameraFrame", None)
        self.assertTrue(callable(camera_frame_class), "CameraFrame must be implemented")
        cameras = {
            "external": camera_frame_class(image=image, timestamp=100.04),
            "wrist": camera_frame_class(image=image.copy(), timestamp=100.05),
        }

        sample = sync.build(arm, cameras, host_timestamp=100.06)

        self.assertEqual(sample.state.shape, (7,))
        self.assertEqual(sample.action.shape, (7,))
        self.assertEqual(set(sample.images), {"external", "wrist"})
        self.assertEqual(getattr(sample, "host_timestamp", None), 100.06)
        np.testing.assert_allclose(sample.stream_age_s, [0.06, 0.05, 0.04, 0.03], atol=1e-6)
        np.testing.assert_allclose(sample.camera_age_s, [0.02, 0.01], atol=1e-6)

    def test_rejects_stale_robot_stream(self):
        """state 旧 0.25s 必须拒绝；失败=过期反馈写进数据集。"""
        sync = core.SampleSynchronizer(max_stream_age_s=0.2)
        arm = core.RawArmFrame(
            state_joints=[0] * 6,
            state_gripper=0,
            action_joints=[0] * 6,
            action_gripper=0,
            state_joint_timestamp=100.0,
            state_gripper_timestamp=100.1,
            action_joint_timestamp=100.1,
            action_gripper_timestamp=100.1,
            state_joint_hz=50.0,
            state_gripper_hz=50.0,
            action_joint_hz=50.0,
            action_gripper_hz=50.0,
        )
        image = np.zeros((4, 6, 3), dtype=np.uint8)
        cameras = {
            "external": core.CameraFrame(image, 100.25),
            "wrist": core.CameraFrame(image.copy(), 100.25),
        }

        with self.assertRaisesRegex(RuntimeError, "stale stream: state_joints"):
            sync.build(arm, cameras, host_timestamp=100.25)

    def test_allows_held_leader_action_while_follower_feedback_is_fresh(self):
        """action Hz=0/旧 0.5s 仍通过；失败=leader 静止时整段采集丢帧。"""
        sync = core.SampleSynchronizer(max_stream_age_s=0.2)
        arm = core.RawArmFrame(
            state_joints=[0] * 6,
            state_gripper=0,
            action_joints=[1_000] * 6,
            action_gripper=10_000,
            state_joint_timestamp=100.49,
            state_gripper_timestamp=100.49,
            action_joint_timestamp=100.0,
            action_gripper_timestamp=100.0,
            state_joint_hz=200.0,
            state_gripper_hz=200.0,
            action_joint_hz=0.0,
            action_gripper_hz=0.0,
        )
        image = np.zeros((4, 6, 3), dtype=np.uint8)
        cameras = {
            "external": core.CameraFrame(image, 100.49),
            "wrist": core.CameraFrame(image.copy(), 100.49),
        }

        sample = sync.build(arm, cameras, host_timestamp=100.5)

        np.testing.assert_allclose(sample.stream_age_s, [0.01, 0.01, 0.5, 0.5], atol=1e-6)
        np.testing.assert_allclose(sample.action[:6], np.deg2rad([1.0] * 6), atol=1e-6)

    def test_rejects_camera_pair_with_excessive_skew(self):
        """相机偏斜 0.2s 必须拒绝；失败=图像与状态不同步。"""
        sync = core.SampleSynchronizer(max_camera_skew_s=0.08)
        arm = core.RawArmFrame(
            state_joints=[0] * 6,
            state_gripper=0,
            action_joints=[0] * 6,
            action_gripper=0,
            state_joint_timestamp=100.2,
            state_gripper_timestamp=100.2,
            action_joint_timestamp=100.2,
            action_gripper_timestamp=100.2,
            state_joint_hz=50.0,
            state_gripper_hz=50.0,
            action_joint_hz=50.0,
            action_gripper_hz=50.0,
        )
        image = np.zeros((4, 6, 3), dtype=np.uint8)
        cameras = {
            "external": core.CameraFrame(image, 100.0),
            "wrist": core.CameraFrame(image.copy(), 100.2),
        }

        with self.assertRaisesRegex(RuntimeError, "camera skew"):
            sync.build(arm, cameras, host_timestamp=100.21)


class TestCamera(unittest.TestCase):
    def test_preview_places_external_left_and_wrist_right_in_bgr(self):
        """预览左 external、右 wrist 且 RGB→BGR；失败=现场判断方向/颜色错。"""
        preview_frames = {
            "external": core.CameraFrame(
                np.full((2, 3, 3), [10, 20, 30], dtype=np.uint8), 1.0
            ),
            "wrist": core.CameraFrame(
                np.full((2, 3, 3), [40, 50, 60], dtype=np.uint8), 1.0
            ),
        }

        composed = camera_module.compose_preview_frame(preview_frames)

        self.assertEqual(composed.shape, (2, 6, 3))
        np.testing.assert_array_equal(composed[0, 0], [30, 20, 10])
        np.testing.assert_array_equal(composed[0, -1], [60, 50, 40])

    def test_preview_window_displays_composed_frame_and_closes(self):
        """预览窗口 show/waitKey(1)/close 都要调用；失败=窗口不关或阻塞采集循环。"""
        displayed = []
        delays = []
        closed = []
        preview = camera_module.CameraPreview(
            show_fn=lambda title, frame: displayed.append((title, frame.copy())),
            wait_key_fn=lambda delay: delays.append(delay),
            close_fn=lambda title: closed.append(title),
        )
        frames = {
            "external": core.CameraFrame(np.zeros((1, 2, 3), dtype=np.uint8), 1.0),
            "wrist": core.CameraFrame(np.ones((1, 2, 3), dtype=np.uint8), 1.0),
        }

        preview.show(frames)
        preview.close()

        self.assertEqual(displayed[0][0], "Piper: external (left) | wrist (right)")
        self.assertEqual(displayed[0][1].shape, (1, 4, 3))
        self.assertEqual(delays, [1])
        self.assertEqual(closed, ["Piper: external (left) | wrist (right)"])

    def test_device_path_is_resolved_to_opencv_integer_index(self):
        """/dev/video2 → OpenCV 索引 2；失败=直接传路径给 VideoCapture 打不开相机。"""
        received_devices = []

        class FakeCapture:
            def isOpened(self):
                return True

            def set(self, _key, _value):
                return True

            def release(self):
                pass

        camera_module.OpenCVCamera(
            "/dev/video2",
            width=1,
            height=1,
            fps=10,
            capture_factory=lambda device: received_devices.append(device) or FakeCapture(),
        )

        self.assertEqual(received_devices, [2])

    def test_read_returns_rgb_frame_with_capture_timestamp(self):
        """读出的 BGR 转 RGB、时间戳取注入 clock；失败=颜色通道或时间戳错。"""
        class FakeCapture:
            def isOpened(self):
                return True

            def set(self, _key, _value):
                return True

            def read(self):
                return True, np.array([[[1, 2, 3]]], dtype=np.uint8)

            def release(self):
                pass

        camera_class = getattr(camera_module, "OpenCVCamera", None)
        self.assertTrue(callable(camera_class), "OpenCVCamera must be implemented")
        camera = camera_class("/dev/video-test", width=1, height=1, fps=10, capture_factory=lambda _: FakeCapture())

        frame = camera.read(clock=lambda: 123.5)

        np.testing.assert_array_equal(frame.image, np.array([[[3, 2, 1]]], dtype=np.uint8))
        self.assertEqual(frame.timestamp, 123.5)

    def test_read_rejects_camera_that_ignored_requested_resolution(self):
        """相机忽略请求分辨率时必须报错；失败=形状对不上 schema 却静默入库。"""
        class FakeCapture:
            def isOpened(self):
                return True

            def set(self, _key, _value):
                return True

            def read(self):
                return True, np.zeros((2, 2, 3), dtype=np.uint8)

            def release(self):
                pass

        camera = camera_module.OpenCVCamera(
            "/dev/video-test", width=1, height=1, fps=10, capture_factory=lambda _: FakeCapture()
        )

        with self.assertRaisesRegex(RuntimeError, "unexpected frame shape"):
            camera.read()


class TestDataset(unittest.TestCase):
    def test_episode_writer_creates_reloadable_lerobot_episode(self):
        """写 1 集后 inspect_dataset 得 1 集 2 帧且 issues 空；失败=LeRobot v3 落盘契约坏。"""
        feature_builder = getattr(dataset_module, "build_features", None)
        writer_class = getattr(dataset_module, "EpisodeWriter", None)
        self.assertTrue(callable(feature_builder), "build_features must be implemented")
        self.assertTrue(callable(writer_class), "EpisodeWriter must be implemented")
        features = feature_builder(height=4, width=6, use_videos=False)
        image = np.zeros((4, 6, 3), dtype=np.uint8)
        arm = core.RawArmFrame(
            state_joints=[0] * 6,
            state_gripper=0,
            action_joints=[0] * 6,
            action_gripper=0,
            state_joint_timestamp=1.0,
            state_gripper_timestamp=1.0,
            action_joint_timestamp=1.0,
            action_gripper_timestamp=1.0,
            state_joint_hz=50.0,
            state_gripper_hz=50.0,
            action_joint_hz=50.0,
            action_gripper_hz=50.0,
        )
        sample = core.SampleSynchronizer().build(
            arm,
            {
                "external": core.CameraFrame(image, 1.0),
                "wrist": core.CameraFrame(image.copy(), 1.0),
            },
            host_timestamp=1.0,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "dataset"
            writer = writer_class.create(
                repo_id="local/piper_test",
                root=root,
                fps=10,
                features=features,
                use_videos=False,
            )
            writer.add(sample, task="按示范搬运方块", episode_timestamp=0.0)
            held_arm = core.RawArmFrame(
                state_joints=[0] * 6,
                state_gripper=0,
                action_joints=[0] * 6,
                action_gripper=0,
                state_joint_timestamp=1.49,
                state_gripper_timestamp=1.49,
                action_joint_timestamp=1.0,
                action_gripper_timestamp=1.0,
                state_joint_hz=50.0,
                state_gripper_hz=50.0,
                action_joint_hz=0.0,
                action_gripper_hz=0.0,
            )
            held_sample = core.SampleSynchronizer().build(
                held_arm,
                {
                    "external": core.CameraFrame(image, 1.49),
                    "wrist": core.CameraFrame(image.copy(), 1.49),
                },
                host_timestamp=1.5,
            )
            writer.add(held_sample, task="按示范搬运方块", episode_timestamp=0.1)
            writer.save_episode()
            writer.finalize()

            self.assertTrue((root / "meta" / "info.json").exists())
            self.assertTrue(any((root / "data").rglob("*.parquet")))
            inspect_dataset = getattr(check_module, "inspect_dataset", None)
            self.assertTrue(callable(inspect_dataset), "inspect_dataset must be implemented")
            report = inspect_dataset(root)
            self.assertEqual(report["episodes"], 1)
            self.assertEqual(report["frames"], 2)
            self.assertEqual(report["issues"], [])


class TestCli(unittest.TestCase):
    def test_open_devices_closes_first_camera_if_second_camera_fails(self):
        """第二台相机失败要关掉第一台；失败=句柄泄漏，下次 record 打不开。"""
        cameras = []

        class FakeCamera:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        def camera_factory(path, *_args):
            if path == "/dev/wrist":
                raise RuntimeError("wrist unavailable")
            camera = FakeCamera()
            cameras.append(camera)
            return camera

        args = SimpleNamespace(
            can="can0",
            external_camera="/dev/external",
            wrist_camera="/dev/wrist",
            width=640,
            height=480,
            camera_fps=30,
        )
        with patch.object(cli_module, "PiperReadOnlySource", return_value=object()), patch.object(
            cli_module, "OpenCVCamera", side_effect=camera_factory
        ):
            with self.assertRaisesRegex(RuntimeError, "wrist unavailable"):
                cli_module._open_devices(args)

        self.assertTrue(cameras[0].closed)

    def test_record_dry_run_prints_resolved_plan_without_creating_dataset(self):
        """--dry-run 只打印计划、不建 root；失败=dry-run 变成了真采集。"""
        main = getattr(cli_module, "main", None)
        self.assertTrue(callable(main), "CLI main must be implemented")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "dataset"
            stdout = io.StringIO()
            with redirect_stdout(stdout):
                status = main(
                    [
                        "record",
                        "--dry-run",
                        "--root",
                        str(root),
                        "--repo-id",
                        "local/piper_first10",
                        "--episodes",
                        "3",
                        "--goal-sequence",
                        "left,center,right",
                        "--preview",
                    ]
                )

            self.assertEqual(status, 0)
            self.assertIn('"goal_sequence": [', stdout.getvalue())
            self.assertIn('"right"', stdout.getvalue())
            self.assertIn('"camera_fps": 30', stdout.getvalue())
            self.assertIn('"preview": true', stdout.getvalue())
            self.assertFalse(root.exists())

    def test_probe_snapshot_reports_control_and_feedback_streams(self):
        """probe 报告四路 Hz 与 valid；失败=坏链路被报成 valid。"""
        probe_snapshot = getattr(cli_module, "probe_snapshot", None)
        self.assertTrue(callable(probe_snapshot), "probe_snapshot must be implemented")
        arm = core.RawArmFrame(
            state_joints=[0] * 6,
            state_gripper=0,
            action_joints=[1] * 6,
            action_gripper=1,
            state_joint_timestamp=10.0,
            state_gripper_timestamp=10.0,
            action_joint_timestamp=10.0,
            action_gripper_timestamp=10.0,
            state_joint_hz=50.0,
            state_gripper_hz=25.0,
            action_joint_hz=50.0,
            action_gripper_hz=25.0,
        )
        image = np.zeros((4, 6, 3), dtype=np.uint8)

        report = probe_snapshot(
            arm,
            {
                "external": core.CameraFrame(image, 10.01),
                "wrist": core.CameraFrame(image.copy(), 10.02),
            },
            host_timestamp=10.03,
        )

        self.assertEqual(report["stream_hz"]["follower_joints"], 50.0)
        self.assertEqual(report["stream_hz"]["leader_gripper"], 25.0)
        self.assertEqual(report["camera_shapes"]["external"], [4, 6, 3])
        self.assertTrue(report["valid"])

    def test_capture_frames_adds_exact_episode_length(self):
        """帧数与 episode 时间轴（fps=10 → 0.0/0.1/0.2）；失败=时长对不上。"""
        capture_frames = getattr(cli_module, "capture_frames", None)
        self.assertTrue(callable(capture_frames), "capture_frames must be implemented")

        class FakeWriter:
            def __init__(self):
                self.frames = []

            def add(self, sample, task, episode_timestamp):
                self.frames.append((sample, task, episode_timestamp))

        writer = FakeWriter()
        samples = iter([object(), object(), object()])
        capture_frames(
            writer=writer,
            sample_reader=lambda: next(samples),
            task="按示范搬运方块",
            frame_count=3,
            fps=10,
        )

        self.assertEqual(len(writer.frames), 3)
        self.assertEqual([item[2] for item in writer.frames], [0.0, 0.1, 0.2])


if __name__ == "__main__":
    unittest.main()
