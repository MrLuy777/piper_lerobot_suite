"""Offline unit tests for piper_suite.data (collect, validate, merge, split)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from lerobot.datasets.lerobot_dataset import LeRobotDataset

from piper_suite.config.machine import CameraConfig, MachineConfig
from piper_suite.data.collect import (
    EpisodeWriter,
    SampleSynchronizer,
    append_episode_annotation,
    capture_frames,
    probe_snapshot,
    promote_dataset,
    record_session,
    run_probe,
    write_collection_spec,
)
from piper_suite.data.merge import merge_datasets
from piper_suite.data.relabel import copy_and_relabel_dataset
from piper_suite.data.split import compute_split
from piper_suite.data.validate import validate_dataset
from piper_suite.errors import RuntimeFailure, ValidationError
from piper_suite.hardware.camera import CameraFrame
from piper_suite.hardware.can import RawArmFrame
from piper_suite.specs import STANDARD_FEATURE_KEYS


def _sample_arm(host_ts: float, *, state_age: float = 0.01) -> RawArmFrame:
    return RawArmFrame(
        state_joints=[0.0, 10_000.0, -20_000.0, 0.0, 5_000.0, 0.0],
        state_gripper=40_000.0,
        action_joints=[1_000.0, 11_000.0, -19_000.0, 0.0, 6_000.0, 0.0],
        action_gripper=42_000.0,
        state_joint_timestamp=host_ts - state_age,
        state_gripper_timestamp=host_ts - state_age,
        action_joint_timestamp=host_ts - 0.02,
        action_gripper_timestamp=host_ts - 0.02,
        state_joint_hz=200.0,
        state_gripper_hz=200.0,
        action_joint_hz=180.0,
        action_gripper_hz=180.0,
    )


def _sample_cameras(host_ts: float, *, skew: float = 0.01, shape=(64, 64)) -> dict[str, CameraFrame]:
    h, w = shape
    return {
        "external": CameraFrame(image=np.full((h, w, 3), 120, dtype=np.uint8), timestamp=host_ts - 0.01),
        "wrist": CameraFrame(image=np.full((h, w, 3), 80, dtype=np.uint8), timestamp=host_ts - 0.01 - skew),
    }


def _create_dataset(
    root: Path,
    *,
    repo_id: str,
    task: str,
    layout_id: str,
    goals: list[str],
    fps: int = 10,
) -> Path:
    sync = SampleSynchronizer()
    writer = EpisodeWriter.create(
        repo_id=repo_id,
        root=root,
        fps=fps,
        external_shape=(64, 64),
        wrist_shape=(64, 64),
        use_videos=False,
    )
    write_collection_spec(
        root,
        {
            "root": str(root),
            "repo_id": repo_id,
            "task": task,
            "layout_id": layout_id,
            "episodes": len(goals),
            "goal_sequence": goals,
            "fps": fps,
        },
    )
    t0 = 1_700_000_000.0
    for ep_idx, goal in enumerate(goals):
        for frame_idx in range(3):
            ts = t0 + ep_idx * 10.0 + frame_idx * 0.1
            sample = sync.build(_sample_arm(ts), _sample_cameras(ts), host_timestamp=ts)
            writer.add(sample, task=task)
        writer.save_episode()
        append_episode_annotation(
            root,
            ep_idx,
            goal_region=goal,
            layout_id=layout_id,
            task=task,
        )
    writer.finalize()
    return root


def test_collect_writes_only_standard_3_way_features_and_separates_quality(tmp_path: Path) -> None:
    root = _create_dataset(
        tmp_path / "batch1",
        repo_id="local/batch1",
        task="pickcube",
        layout_id="layout-A",
        goals=["left", "center"],
    )

    reloaded = LeRobotDataset(repo_id="local/batch1", root=root)
    assert set(reloaded.features) >= STANDARD_FEATURE_KEYS
    for legacy_key in (
        "observation.state_raw",
        "action_raw",
        "observation.stream_age_s",
        "observation.camera_age_s",
        "observation.stream_hz",
        "observation.host_time_s",
    ):
        assert legacy_key not in reloaded.features

    quality = json.loads((root / "meta" / "piper_quality.json").read_text(encoding="utf-8"))
    assert quality["total_episodes"] == 2
    assert quality["total_frames"] == 6
    assert quality["max_state_age_s"] <= 0.2
    assert quality["min_state_hz"] >= 180.0

    report = validate_dataset(root, expect_episodes=2)
    assert report.ok, report.issues


def test_probe_snapshot_and_capture_frames_contract(tmp_path: Path) -> None:
    ts = 1_700_000_000.0
    ok_snap = probe_snapshot(_sample_arm(ts), _sample_cameras(ts), ts)
    assert ok_snap["valid"] is True
    assert ok_snap["error"] is None

    bad_snap = probe_snapshot(_sample_arm(ts, state_age=0.5), _sample_cameras(ts), ts)
    assert bad_snap["valid"] is False
    assert "stale" in str(bad_snap["error"])

    sync = SampleSynchronizer()
    with pytest.raises(RuntimeFailure, match="偏斜"):
        sync.build(_sample_arm(ts), _sample_cameras(ts, skew=0.2), ts)

    writer = EpisodeWriter.create(
        "local/paced",
        tmp_path / "paced",
        fps=10,
        external_shape=(64, 64),
        use_videos=False,
    )
    capture_frames(
        writer,
        lambda: sync.build(_sample_arm(ts), _sample_cameras(ts), ts),
        task="pickcube",
        frame_count=2,
        fps=10,
        sleep=lambda _: None,
    )
    writer.save_episode()
    writer.finalize()
    assert (tmp_path / "paced" / "meta" / "piper_quality.json").is_file()


def test_validate_requires_mandatory_annotations_p3_2(tmp_path: Path) -> None:
    root = _create_dataset(
        tmp_path / "ds",
        repo_id="local/ds",
        task="pickcube",
        layout_id="layout-A",
        goals=["left"],
    )
    (root / "meta" / "piper_episodes.jsonl").unlink()
    report = validate_dataset(root)
    assert not report.ok
    assert any("piper_episodes.jsonl" in issue for issue in report.issues)


def test_merge_and_stratified_split_and_promote(tmp_path: Path) -> None:
    staging = tmp_path / "captures"
    archive = tmp_path / "archive"
    staging.mkdir()
    archive.mkdir()

    b1 = _create_dataset(
        staging / "20261214_1000_pickcube_A",
        repo_id="local/b1",
        task="pickcube",
        layout_id="layout-A",
        goals=["left", "center"],
    )
    b2 = _create_dataset(
        staging / "20261214_1010_pickcube_B",
        repo_id="local/b2",
        task="pickcube",
        layout_id="layout-B",
        goals=["right"],
    )

    promoted_b1 = promote_dataset(b1, archive, expect_episodes=2)
    promoted_b2 = promote_dataset(b2, archive, expect_episodes=1)
    assert promoted_b1.is_dir() and not b1.exists()
    assert promoted_b2.is_dir()

    merged_root = archive / "pickcube" / "merged_all"
    result = merge_datasets([promoted_b1, promoted_b2], merged_root)
    assert result["total_episodes"] == 3
    assert result["total_frames"] == 9
    assert validate_dataset(merged_root, expect_episodes=3).ok

    split_layout = compute_split(merged_root, holdout_layout_ids=["layout-B"])
    assert split_layout.holdout_episodes == (2,)
    assert split_layout.train_episodes == (0, 1)

    split_region = compute_split(merged_root, holdout_goal_regions=["left"])
    assert split_region.holdout_episodes == (0,)
    assert split_region.train_episodes == (1, 2)

    with pytest.raises(ValidationError, match="未匹配"):
        compute_split(merged_root, holdout_layout_ids=["layout-Z"])


class _FakeConn:
    def __init__(self, can_interface: str) -> None:
        self.can_interface = can_interface
        self.connected = False
        self.t = 1_700_000_000.0

    def connect(self) -> None:
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def wait_fresh(self, **_kwargs) -> RawArmFrame:
        return _sample_arm(self.t)

    def read_frame(self) -> RawArmFrame:
        return _sample_arm(self.t)


class _FakeCamera:
    def __init__(self, conn: _FakeConn, *, skew: float = 0.0) -> None:
        self.conn = conn
        self.skew = skew
        self.closed = False

    def read(self) -> CameraFrame:
        return CameraFrame(
            image=np.full((64, 64, 3), 100, dtype=np.uint8),
            timestamp=self.conn.t - 0.01 - self.skew,
        )

    def close(self) -> None:
        self.closed = True


def _fake_machine(tmp_path: Path) -> MachineConfig:
    return MachineConfig(
        can_interface="can0",
        external_camera=CameraConfig(path="/dev/video0", width=64, height=64, fps=10),
        wrist_camera=CameraConfig(path="/dev/video2", width=64, height=64, fps=10),
        captures_dir=tmp_path / "captures",
        data_dir=tmp_path / "data",
    )


def test_run_probe_and_record_session_dry_run(tmp_path: Path) -> None:
    machine = _fake_machine(tmp_path)
    conn = _FakeConn("can0")
    tick = {"now": 0.0}

    def mono() -> float:
        return tick["now"]

    def sleep(dt: float) -> None:
        tick["now"] += dt
        conn.t += dt

    probe_report = run_probe(
        machine,
        duration_s=0.25,
        fps=10,
        connection_factory=lambda _can: conn,
        camera_factory=lambda cfg: _FakeCamera(conn, skew=0.0 if "0" in cfg.path else 0.005),
        clock=lambda: conn.t,
        mono=mono,
        sleep=sleep,
    )
    assert probe_report["valid"] is True
    assert probe_report["valid_snapshots"] == 3
    assert conn.connected is False

    ds_root = tmp_path / "rec_ds"
    dry = record_session(
        machine,
        root=ds_root,
        repo_id="local/rec",
        task="pickcube",
        layout_id="layout-A",
        goal_sequence=["left", "right"],
        fps=10,
        episode_seconds=0.2,
        dry_run=True,
    )
    assert dry["dry_run"] is True
    assert not ds_root.exists()


def test_run_probe_prefers_last_valid_snapshot_when_leader_stops_late(tmp_path: Path) -> None:
    machine = _fake_machine(tmp_path)
    tick = {"now": 0.0}

    class _StoppingLeaderConn(_FakeConn):
        def __init__(self, can_interface: str) -> None:
            super().__init__(can_interface)
            self.calls = 0

        def read_frame(self) -> RawArmFrame:
            self.calls += 1
            frame = _sample_arm(self.t)
            if self.calls >= 3:
                return RawArmFrame(
                    state_joints=frame.state_joints,
                    state_gripper=frame.state_gripper,
                    action_joints=frame.action_joints,
                    action_gripper=frame.action_gripper,
                    state_joint_timestamp=frame.state_joint_timestamp,
                    state_gripper_timestamp=frame.state_gripper_timestamp,
                    action_joint_timestamp=self.t - 0.25,
                    action_gripper_timestamp=self.t - 0.25,
                    state_joint_hz=200.0,
                    state_gripper_hz=200.0,
                    action_joint_hz=0.0,
                    action_gripper_hz=0.0,
                )
            return frame

    conn = _StoppingLeaderConn("can0")

    def sleep(dt: float) -> None:
        tick["now"] += dt
        conn.t += dt

    report = run_probe(
        machine,
        duration_s=0.25,
        fps=10,
        connection_factory=lambda _can: conn,
        camera_factory=lambda cfg: _FakeCamera(conn, skew=0.0 if "0" in cfg.path else 0.005),
        clock=lambda: conn.t,
        mono=lambda: tick["now"],
        sleep=sleep,
    )
    assert report["valid"] is True
    assert report["error"] is None
    assert report["valid_snapshots"] == 2
    assert report["stream_hz"]["leader_joints"] > 0.0


class _FakeGrabber:
    """Stand-in for ThreadedCameraGrabber: always returns a fresh frame."""

    def __init__(self, skew: float = 0.0) -> None:
        import threading

        self.skew = skew
        self.camera = None
        self._thread = object()
        self._lock = threading.Lock()
        self._frame = None

    def start(self) -> None:
        return None

    def close(self) -> None:
        return None

    def latest(self, timeout_s: float = 1.0, *, max_stale_s: float | None = None) -> CameraFrame:
        import time as _time

        return CameraFrame(
            image=np.full((64, 64, 3), 100, dtype=np.uint8),
            timestamp=_time.time() - 0.005 - self.skew,
        )


def _record_kwargs(tmp_path: Path, conn, *, name: str, goals: list[str], events: dict, loop=None) -> dict:
    from piper_suite.adapter.robot import PiperFollower

    def robot_factory(cfg, c):
        return PiperFollower(
            cfg,
            connection=c,
            grabbers={"external": _FakeGrabber(), "wrist": _FakeGrabber(0.005)},
        )

    def dataset_factory(**kw):
        return EpisodeWriter.create(
            repo_id=kw["repo_id"],
            root=kw["root"],
            fps=kw["fps"],
            external_shape=(64, 64),
            wrist_shape=(64, 64),
            use_videos=False,
        ).dataset

    kwargs = {
        "machine": _fake_machine(tmp_path),
        "root": tmp_path / name,
        "repo_id": f"local/{name}",
        "task": "pickcube",
        "layout_id": "layout-A",
        "goal_sequence": goals,
        "fps": 10,
        "episode_seconds": 0.3,
        "reset_seconds": 0.1,
        "preview": False,
        "display_data": False,
        "connection_factory": lambda _can: conn,
        "robot_factory": robot_factory,
        "dataset_factory": dataset_factory,
        "wait_ready_fn": lambda _total, _goal: None,
        "events": events,
    }
    if loop is not None:
        kwargs["record_loop_fn"] = loop
    return kwargs


class _RealtimeConn(_FakeConn):
    def wait_fresh(self, **_kwargs) -> RawArmFrame:
        import time as _time

        return _sample_arm(_time.time())

    def read_frame(self) -> RawArmFrame:
        import time as _time

        return _sample_arm(_time.time())


def _new_events() -> dict[str, bool]:
    return {"exit_early": False, "rerecord_episode": False, "stop_recording": False}


def test_record_session_uses_lerobot_record_loop_with_rerecord(tmp_path: Path) -> None:
    from lerobot.scripts.lerobot_record import record_loop as real_loop

    events = _new_events()
    calls = {"n": 0}

    def loop(**kw):
        real_loop(**kw)
        if kw["dataset"] is not None:
            calls["n"] += 1
            if calls["n"] == 1:  # operator presses "Left": redo the first take
                events["rerecord_episode"] = True

    conn = _RealtimeConn("can0")
    res = record_session(**_record_kwargs(tmp_path, conn, name="rec_ds", goals=["left", "right"], events=events, loop=loop))
    assert res["accepted"] == 2 and res["requested"] == 2
    assert calls["n"] == 3  # 1 discarded take + 2 saved
    assert conn.connected is False
    root = tmp_path / "rec_ds"
    assert validate_dataset(root, expect_episodes=2).ok
    quality = json.loads((root / "meta" / "piper_quality.json").read_text(encoding="utf-8"))
    assert quality["total_episodes"] == 2 and quality["total_frames"] > 0


def test_record_session_allows_unmoved_leader_and_falls_back_to_state(tmp_path: Path) -> None:
    import time as _time

    class _IdleStartConn(_RealtimeConn):
        def __init__(self, can_interface: str) -> None:
            super().__init__(can_interface)
            self.calls = 0

        def read_frame(self) -> RawArmFrame:
            self.calls += 1
            base = _sample_arm(_time.time())
            if self.calls <= 2:  # first observation + first teleop read: leader silent
                return RawArmFrame(
                    state_joints=base.state_joints,
                    state_gripper=base.state_gripper,
                    action_joints=[0.0] * 6,
                    action_gripper=0.0,
                    state_joint_timestamp=base.state_joint_timestamp,
                    state_gripper_timestamp=base.state_gripper_timestamp,
                    action_joint_timestamp=0.0,
                    action_gripper_timestamp=0.0,
                    state_joint_hz=200.0,
                    state_gripper_hz=200.0,
                    action_joint_hz=0.0,
                    action_gripper_hz=0.0,
                )
            return base

    conn = _IdleStartConn("can0")
    res = record_session(
        **_record_kwargs(tmp_path, conn, name="idle_ds", goals=["center"], events=_new_events())
    )
    assert res["accepted"] == 1
    reloaded = LeRobotDataset(repo_id="local/idle_ds", root=tmp_path / "idle_ds")
    frame0 = reloaded[0]
    np.testing.assert_allclose(frame0["action"].numpy(), frame0["observation.state"].numpy(), atol=1e-6)
    frame1 = reloaded[1]
    assert not np.allclose(frame1["action"].numpy(), frame1["observation.state"].numpy())


def test_passive_follower_never_writes_can_and_rejects_execute(tmp_path: Path) -> None:
    from piper_suite.adapter.robot import PiperFollower, PiperFollowerConfig

    class _SpyConn(_RealtimeConn):
        def send_joint_target(self, *a, **k):
            raise AssertionError("passive follower must not write CAN")

    machine = _fake_machine(tmp_path)
    cfg = PiperFollowerConfig.from_machine_config(machine, execute=False)
    cfg.passive_follow = True
    robot = PiperFollower(cfg, connection=_SpyConn("can0"), grabbers={"external": _FakeGrabber(), "wrist": _FakeGrabber()})
    robot.connect()
    action = {f"joint_{i}": 0.1 for i in range(1, 7)} | {"gripper": 0.01}
    assert robot.send_action(action) == action

    bad = PiperFollowerConfig.from_machine_config(machine, execute=True)
    bad.passive_follow = True
    robot2 = PiperFollower(bad, connection=_SpyConn("can0"), grabbers={})
    robot2._connected = True
    with pytest.raises(ValidationError, match="passive_follow"):
        robot2.send_action(action)


def test_record_session_auto_display_data_respects_display_env(tmp_path: Path, monkeypatch) -> None:
    conn = _RealtimeConn("can0")
    kwargs = _record_kwargs(tmp_path, conn, name="disp_ds", goals=["center"], events=_new_events())
    del kwargs["display_data"]

    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    res = record_session(**kwargs)
    assert res["accepted"] == 1


def test_record_session_streams_rerun_while_waiting_ready(tmp_path: Path, monkeypatch) -> None:
    import time as _time

    import lerobot.scripts.lerobot_record as lr
    import lerobot.utils.visualization_utils as vu

    logged: list[dict] = []
    stub_log = lambda mode, observation=None, **kw: logged.append({"mode": mode, "obs": observation})
    monkeypatch.setattr(vu, "init_visualization", lambda *a, **kw: None)
    monkeypatch.setattr(vu, "shutdown_visualization", lambda *a, **kw: None)
    monkeypatch.setattr(vu, "log_visualization_data", stub_log)
    monkeypatch.setattr(lr, "log_visualization_data", stub_log)

    conn = _RealtimeConn("can0")
    kwargs = _record_kwargs(tmp_path, conn, name="stream_ds", goals=["center"], events=_new_events())
    kwargs["display_data"] = True
    kwargs["wait_ready_fn"] = lambda _total, _goal: _time.sleep(0.3)

    res = record_session(**kwargs)
    assert res["accepted"] == 1
    assert len(logged) >= 3


def test_record_session_confirm_before_and_after_episode_with_hotkeys(tmp_path: Path, monkeypatch) -> None:
    import threading
    import time as _time

    import lerobot.utils.keyboard_input as ki

    captured_on_key = {}

    class _FakeListener:
        def stop(self) -> None:
            return None

    def fake_create_key_listener(on_key, **_kwargs):
        captured_on_key["fn"] = on_key
        return _FakeListener()

    monkeypatch.setattr(ki, "create_key_listener", fake_create_key_listener)

    conn = _RealtimeConn("can0")
    kwargs = _record_kwargs(tmp_path, conn, name="hotkey_ds", goals=["left", "right"], events=_new_events())
    del kwargs["events"]
    del kwargs["wait_ready_fn"]
    kwargs["reset_seconds"] = 0.0
    kwargs["episode_seconds"] = 0.25

    def driver() -> None:
        while "fn" not in captured_on_key:
            _time.sleep(0.01)
        send = captured_on_key["fn"]
        # Unmapped keys in READY must be ignored; 'n' starts episode 1, 'r' discards after recording
        _time.sleep(0.05)
        for ignored in ("enter", "space", "right", "s", "r"):
            send(ignored)
        _time.sleep(0.02)
        send("n")
        _time.sleep(0.35)
        send("r")
        # Re-take episode 1: 'n' starts, finish early with 'n', unmapped 'n' in CONFIRM ignored, 's' saves
        _time.sleep(0.08)
        send("n")
        _time.sleep(0.1)
        send("n")
        _time.sleep(0.05)
        for ignored in ("enter", "space", "right", "n"):
            send(ignored)
        _time.sleep(0.02)
        send("s")
        # Episode 2: 'n' starts, then abort without saving via 'q'
        _time.sleep(0.08)
        send("n")
        _time.sleep(0.35)
        send("q")

    t = threading.Thread(target=driver, daemon=True)
    t.start()
    res = record_session(**kwargs)
    t.join(timeout=2.0)

    assert res["accepted"] == 1
    assert res["requested"] == 2
    assert validate_dataset(tmp_path / "hotkey_ds", expect_episodes=1).ok


def test_record_session_confirm_save_fn_callbacks(tmp_path: Path, capsys) -> None:
    import re

    conn = _RealtimeConn("can0")
    ready_calls: list[str] = []
    confirm_calls: list[tuple[int, str, int]] = []
    decisions = iter(["rerecord", "save"])

    kwargs = _record_kwargs(tmp_path, conn, name="cb_ds", goals=["center"], events=_new_events())
    kwargs["wait_ready_fn"] = lambda _total, goal: ready_calls.append(goal)
    kwargs["confirm_save_fn"] = lambda ep, goal, frames: (
        confirm_calls.append((ep, goal, frames)) or next(decisions)
    )

    res = record_session(**kwargs)
    assert res["accepted"] == 1
    assert ready_calls == ["center", "center"]
    assert len(confirm_calls) == 2
    assert all(ep == 1 and goal == "center" and frames > 0 for ep, goal, frames in confirm_calls)

    out_lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    ts_pat = re.compile(r"^\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}\] ")
    assert any("READY ep 1/1" in line and ts_pat.match(line) for line in out_lines)
    assert any("REC ep 1/1" in line and ts_pat.match(line) for line in out_lines)
    assert any("CONFIRM ep 1/1" in line and ts_pat.match(line) for line in out_lines)


def test_record_session_and_promote_separate_task_and_data_task_name(tmp_path: Path) -> None:
    """自然语言 --task 写入 LeRobot task 字段，--data-task-name 仅用于归档目录名。"""
    machine = _fake_machine(tmp_path)
    prompt = "Pick up the red cube and place it in the center box"

    with pytest.raises(ValidationError, match="data-task-name"):
        record_session(
            machine,
            root=tmp_path / "bad_ds",
            repo_id="local/bad",
            task=prompt,
            layout_id="RedCube",
            goal_sequence=["center"],
            fps=10,
            episode_seconds=0.2,
            dry_run=True,
        )

    with pytest.raises(ValidationError, match="data_task_name"):
        record_session(
            machine,
            root=tmp_path / "bad_slug",
            repo_id="local/bad",
            task=prompt,
            data_task_name="bad name/with space",
            layout_id="RedCube",
            goal_sequence=["center"],
            fps=10,
            episode_seconds=0.2,
            dry_run=True,
        )

    conn = _RealtimeConn("can0")
    staging = tmp_path / "captures"
    archive = tmp_path / "archive"
    staging.mkdir()
    archive.mkdir()

    ds_root = staging / "20261216_2020_PickCube2Box_RedCube"
    kwargs = _record_kwargs(tmp_path, conn, name="unused", goals=["center"], events=_new_events())
    kwargs["root"] = ds_root
    kwargs["repo_id"] = "local/PickCube2Box_20261216_2020"
    kwargs["task"] = prompt
    kwargs["data_task_name"] = "PickCube2Box"
    kwargs["layout_id"] = "RedCube"

    res = record_session(**kwargs)
    assert res["accepted"] == 1

    reloaded = LeRobotDataset(repo_id="local/PickCube2Box_20261216_2020", root=ds_root)
    assert reloaded[0]["task"] == prompt

    spec = json.loads((ds_root / "meta" / "piper_collection.json").read_text(encoding="utf-8"))
    assert spec["task"] == prompt
    assert spec["data_task_name"] == "PickCube2Box"

    ep_row = json.loads((ds_root / "meta" / "piper_episodes.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert ep_row["task"] == prompt
    assert ep_row["data_task_name"] == "PickCube2Box"

    promoted = promote_dataset(ds_root, archive, expect_episodes=1)
    assert promoted == archive / "PickCube2Box" / "20261216_2020_PickCube2Box_RedCube"
    assert promoted.is_dir()


def test_copy_and_relabel_and_merge_multitask_with_glob(tmp_path: Path) -> None:
    """老数据集副本重标后与新数据集格式完全对齐，且支持通配符批量合并多语言 task。"""
    old_root = _create_dataset(
        tmp_path / "old" / "20261216_1829_PickCube2Box_RedCube",
        repo_id="local/PickCube2Box_old",
        task="PickCube2Box",
        layout_id="RedCube",
        goals=["center", "center"],
    )
    vla_dir = tmp_path / "vla_datasets"
    vla_dir.mkdir()
    relabeled_root = vla_dir / "20261216_1829_PickCube2Box_RedCube"
    red_prompt = "Pick up the red cube and place it in the yellow box"

    plan = copy_and_relabel_dataset(old_root, relabeled_root, task=red_prompt, plan_only=True)
    assert plan["task"] == red_prompt
    assert plan["data_task_name"] == "PickCube2Box"
    assert not relabeled_root.exists()

    relabel_res = copy_and_relabel_dataset(old_root, relabeled_root, task=red_prompt)
    assert relabel_res["total_episodes"] == 2
    assert validate_dataset(relabeled_root, expect_episodes=2).ok

    # Original dataset must remain untouched.
    assert LeRobotDataset(repo_id="local/PickCube2Box_old", root=old_root)[0]["task"] == "PickCube2Box"
    reloaded_relabeled = LeRobotDataset(repo_id="local/PickCube2Box_old", root=relabeled_root)
    assert reloaded_relabeled[0]["task"] == red_prompt
    assert reloaded_relabeled[3]["task"] == red_prompt

    rel_spec = json.loads((relabeled_root / "meta" / "piper_collection.json").read_text(encoding="utf-8"))
    assert rel_spec["task"] == red_prompt
    assert rel_spec["data_task_name"] == "PickCube2Box"
    rel_ep = json.loads(
        (relabeled_root / "meta" / "piper_episodes.jsonl").read_text(encoding="utf-8").splitlines()[0]
    )
    assert rel_ep["task"] == red_prompt
    assert rel_ep["data_task_name"] == "PickCube2Box"

    blue_prompt = "Pick up the blue cube and place it in the left box"
    conn = _RealtimeConn("can0")
    new_root = vla_dir / "20261216_2030_PickBlueCube_BlueCube"
    kwargs = _record_kwargs(tmp_path, conn, name="unused", goals=["left"], events=_new_events())
    kwargs["root"] = new_root
    kwargs["repo_id"] = "local/PickBlueCube_new"
    kwargs["task"] = blue_prompt
    kwargs["data_task_name"] = "PickBlueCube"
    kwargs["layout_id"] = "BlueCube"
    record_session(**kwargs)

    merged_root = tmp_path / "merged_vla"
    merged_res = merge_datasets([str(vla_dir / "*")], merged_root, data_task_name="PickCubeVLA")
    assert merged_res["total_episodes"] == 3
    assert merged_res["data_task_name"] == "PickCubeVLA"
    assert sorted(merged_res["tasks"]) == sorted([red_prompt, blue_prompt])
    assert validate_dataset(merged_root, expect_episodes=3).ok

    reloaded_merged = LeRobotDataset(repo_id=merged_res["repo_id"], root=merged_root)
    ep_tasks = {
        ep_idx: reloaded_merged[start_idx]["task"]
        for ep_idx, start_idx in ((0, 0), (1, 3), (2, 6))
    }
    assert ep_tasks[0] == red_prompt
    assert ep_tasks[1] == red_prompt
    assert ep_tasks[2] == blue_prompt

    merged_spec = json.loads((merged_root / "meta" / "piper_collection.json").read_text(encoding="utf-8"))
    assert merged_spec["task"] == "mixed"
    assert merged_spec["data_task_name"] == "PickCubeVLA"
