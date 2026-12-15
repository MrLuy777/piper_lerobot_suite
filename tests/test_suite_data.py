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


def test_run_probe_and_record_session_offline_with_injected_hooks(tmp_path: Path) -> None:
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

    decisions = iter(["r", "s", "s"])
    rec_conn = _FakeConn("can0")
    tick_rec = {"now": 0.0}
    def _sleep_rec(dt: float) -> None:
        tick_rec["now"] += dt
        rec_conn.t += dt

    res = record_session(
        machine,
        root=ds_root,
        repo_id="local/rec",
        task="pickcube",
        layout_id="layout-A",
        goal_sequence=["left", "right"],
        fps=10,
        episode_seconds=0.2,
        connection_factory=lambda _can: rec_conn,
        camera_factory=lambda cfg: _FakeCamera(rec_conn, skew=0.0 if "0" in cfg.path else 0.005),
        writer_factory=lambda **kw: EpisodeWriter.create(**{**kw, "use_videos": False}),
        wait_ready_fn=lambda _ep, _tot, _goal: None,
        confirm_save_fn=lambda: next(decisions),
        clock=lambda: rec_conn.t,
        mono=lambda: tick_rec["now"],
        sleep=_sleep_rec,
    )
    assert res["accepted"] == 2
    assert res["requested"] == 2
    assert validate_dataset(ds_root, expect_episodes=2).ok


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


def test_record_session_with_grabber_drains_cold_start_skew(tmp_path: Path) -> None:
    import time as _time

    machine = _fake_machine(tmp_path)

    class _RealtimeConn(_FakeConn):
        def wait_fresh(self, **_kwargs) -> RawArmFrame:
            return _sample_arm(_time.time())

        def read_frame(self) -> RawArmFrame:
            return _sample_arm(_time.time())

    class _ColdSkewCam:
        def __init__(self, cfg: CameraConfig) -> None:
            self.cfg = cfg
            self.calls = 0

        def read(self) -> CameraFrame:
            self.calls += 1
            offset = 0.25 if (self.calls == 1 and "video2" in self.cfg.path) else 0.0
            return CameraFrame(
                image=np.full((64, 64, 3), 100, dtype=np.uint8),
                timestamp=_time.time() - 0.005 - offset,
            )

        def close(self) -> None:
            pass

    ds_root = tmp_path / "grabber_ds"
    decisions = iter(["s"])
    res = record_session(
        machine,
        root=ds_root,
        repo_id="local/grabber",
        task="pickcube",
        layout_id="layout-A",
        goal_sequence=["left"],
        fps=10,
        episode_seconds=0.2,
        use_grabber=True,
        connection_factory=lambda _can: _RealtimeConn("can0"),
        camera_factory=_ColdSkewCam,
        writer_factory=lambda **kw: EpisodeWriter.create(**{**kw, "use_videos": False}),
        wait_ready_fn=lambda _ep, _tot, _goal: None,
        confirm_save_fn=lambda: next(decisions),
    )
    assert res["accepted"] == 1
    assert validate_dataset(ds_root, expect_episodes=1).ok


def test_record_session_allows_unmoved_leader_before_start_and_falls_back_to_state(
    tmp_path: Path,
) -> None:
    machine = _fake_machine(tmp_path)
    tick = {"now": 0.0}

    class _IdleStartConn(_FakeConn):
        def __init__(self, can_interface: str) -> None:
            super().__init__(can_interface)
            self.calls = 0

        def read_frame(self) -> RawArmFrame:
            self.calls += 1
            base = _sample_arm(self.t)
            if self.calls == 1:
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

    def sleep(dt: float) -> None:
        tick["now"] += dt
        conn.t += dt

    ds_root = tmp_path / "idle_start_ds"
    decisions = iter(["s"])
    res = record_session(
        machine,
        root=ds_root,
        repo_id="local/idle",
        task="pickcube",
        layout_id="layout-A",
        goal_sequence=["center"],
        fps=10,
        episode_seconds=0.2,
        connection_factory=lambda _can: conn,
        camera_factory=lambda cfg: _FakeCamera(conn, skew=0.0 if "0" in cfg.path else 0.005),
        writer_factory=lambda **kw: EpisodeWriter.create(**{**kw, "use_videos": False}),
        wait_ready_fn=lambda _ep, _tot, _goal: None,
        confirm_save_fn=lambda: next(decisions),
        clock=lambda: conn.t,
        mono=lambda: tick["now"],
        sleep=sleep,
    )
    assert res["accepted"] == 1
    reloaded = LeRobotDataset(repo_id="local/idle", root=ds_root)
    frame0 = reloaded[0]
    np.testing.assert_allclose(frame0["action"].numpy(), frame0["observation.state"].numpy(), atol=1e-6)
    frame1 = reloaded[1]
    assert not np.allclose(frame1["action"].numpy(), frame1["observation.state"].numpy())
