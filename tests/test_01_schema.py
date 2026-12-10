"""无硬件 schema 测试：固定 LeRobot 数据集的字段、维度与 dtype。

任何一条失败都说明 `src/piper_collect/dataset.py` 的对外契约被改了，已采数据与新数据
会不兼容。逐条判定见 docs/01_数据采集/04_校验与归档.md 的「验收」。
"""

from piper_collect.dataset import ARM_NAMES, build_features

STATE_KEYS = (
    "observation.state",
    "observation.state_raw",
    "action",
    "action_raw",
)
STREAM_NAMES = ["state_joints", "state_gripper", "action_joints", "action_gripper"]
EXPECTED_KEYS = {
    *STATE_KEYS,
    "observation.stream_age_s",
    "observation.camera_age_s",
    "observation.stream_hz",
    "observation.host_time_s",
    "observation.images.external",
    "observation.images.wrist",
}


def test_arm_names_are_seven_dimensional() -> None:
    """7 维关节名与顺序固定；失败=改名/改序会让 meta 与训练侧错位。"""
    assert ARM_NAMES == [
        "joint_1",
        "joint_2",
        "joint_3",
        "joint_4",
        "joint_5",
        "joint_6",
        "gripper",
    ]


def test_video_schema_for_480x640() -> None:
    """视频模式的字段全集/dtype/形状固定；失败=build_features 与 v3.0 契约不一致。"""
    features = build_features(480, 640, use_videos=True)

    assert set(features) == EXPECTED_KEYS, (
        f"字段集变了：多了 {set(features) - EXPECTED_KEYS}，少了 {EXPECTED_KEYS - set(features)}；"
        "改字段会让已采数据集与新数据不兼容"
    )

    for key in STATE_KEYS:
        feature = features[key]
        assert feature["dtype"] == "float32", f"{key} 的 dtype 应为 float32，实际 {feature['dtype']}"
        assert feature["shape"] == (7,), f"{key} 的 shape 应为 (7,)，实际 {feature['shape']}"
        assert feature["names"] == ARM_NAMES, f"{key} 的 names 不是 7 维关节名：{feature['names']}"

    assert features["observation.stream_age_s"]["shape"] == (4,), (
        f"stream_age_s 应为 4 路，实际 {features['observation.stream_age_s']['shape']}"
    )
    assert features["observation.stream_age_s"]["names"] == STREAM_NAMES
    assert features["observation.stream_hz"]["shape"] == (4,), (
        f"stream_hz 应为 4 路，实际 {features['observation.stream_hz']['shape']}"
    )
    assert features["observation.stream_hz"]["names"] == STREAM_NAMES

    assert features["observation.camera_age_s"]["shape"] == (2,), (
        f"camera_age_s 应为 2 路，实际 {features['observation.camera_age_s']['shape']}"
    )
    assert features["observation.camera_age_s"]["names"] == ["external", "wrist"]

    assert features["observation.host_time_s"]["dtype"] == "float64", (
        f"host_time_s 应为 float64，实际 {features['observation.host_time_s']['dtype']}"
    )
    assert features["observation.host_time_s"]["shape"] == (2,)
    assert features["observation.host_time_s"]["names"] == ["unix_time_s", "episode_time_s"]

    for key in ("observation.images.external", "observation.images.wrist"):
        feature = features[key]
        assert feature["dtype"] == "video", f"{key} 应为 video，实际 {feature['dtype']}"
        assert feature["shape"] == (480, 640, 3), f"{key} 应为 (480,640,3)，实际 {feature['shape']}"
        assert feature["names"] == ["height", "width", "channel"]


def test_image_mode_uses_image_dtype() -> None:
    """use_videos=False 时必须退化为 image dtype；失败=离线/小图写入分支坏了。"""
    features = build_features(48, 64, use_videos=False)

    for key in ("observation.images.external", "observation.images.wrist"):
        assert features[key]["dtype"] == "image", (
            f"{key} 在 use_videos=False 时仍为 {features[key]['dtype']}；"
            "小分辨率/离线数据集会写不进去"
        )
        assert features[key]["shape"] == (48, 64, 3)
