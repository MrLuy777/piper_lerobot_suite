"""无硬件 schema 测试：固定 LeRobot 数据集的字段、维度与 dtype。"""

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
    features = build_features(480, 640, use_videos=True)

    assert set(features) == EXPECTED_KEYS

    for key in STATE_KEYS:
        feature = features[key]
        assert feature["dtype"] == "float32"
        assert feature["shape"] == (7,)
        assert feature["names"] == ARM_NAMES

    assert features["observation.stream_age_s"]["shape"] == (4,)
    assert features["observation.stream_age_s"]["names"] == STREAM_NAMES
    assert features["observation.stream_hz"]["shape"] == (4,)
    assert features["observation.stream_hz"]["names"] == STREAM_NAMES

    assert features["observation.camera_age_s"]["shape"] == (2,)
    assert features["observation.camera_age_s"]["names"] == ["external", "wrist"]

    assert features["observation.host_time_s"]["dtype"] == "float64"
    assert features["observation.host_time_s"]["shape"] == (2,)
    assert features["observation.host_time_s"]["names"] == ["unix_time_s", "episode_time_s"]

    for key in ("observation.images.external", "observation.images.wrist"):
        feature = features[key]
        assert feature["dtype"] == "video"
        assert feature["shape"] == (480, 640, 3)
        assert feature["names"] == ["height", "width", "channel"]


def test_image_mode_uses_image_dtype() -> None:
    features = build_features(48, 64, use_videos=False)

    for key in ("observation.images.external", "observation.images.wrist"):
        assert features[key]["dtype"] == "image"
        assert features[key]["shape"] == (48, 64, 3)
