"""LeRobot dataset writer."""

from pathlib import Path

import numpy as np
from lerobot.datasets.lerobot_dataset import LeRobotDataset

from .core import SynchronizedSample


ARM_NAMES = ["joint_1", "joint_2", "joint_3", "joint_4", "joint_5", "joint_6", "gripper"]


def build_features(height: int, width: int, use_videos: bool = True) -> dict:
    image_dtype = "video" if use_videos else "image"
    return {
        "observation.state": {"dtype": "float32", "shape": (7,), "names": ARM_NAMES},
        "action": {"dtype": "float32", "shape": (7,), "names": ARM_NAMES},
        "observation.state_raw": {"dtype": "float32", "shape": (7,), "names": ARM_NAMES},
        "action_raw": {"dtype": "float32", "shape": (7,), "names": ARM_NAMES},
        "observation.stream_age_s": {
            "dtype": "float32",
            "shape": (4,),
            "names": ["state_joints", "state_gripper", "action_joints", "action_gripper"],
        },
        "observation.camera_age_s": {
            "dtype": "float32",
            "shape": (2,),
            "names": ["external", "wrist"],
        },
        "observation.stream_hz": {
            "dtype": "float32",
            "shape": (4,),
            "names": ["state_joints", "state_gripper", "action_joints", "action_gripper"],
        },
        "observation.host_time_s": {
            "dtype": "float64",
            "shape": (2,),
            "names": ["unix_time_s", "episode_time_s"],
        },
        "observation.images.external": {
            "dtype": image_dtype,
            "shape": (height, width, 3),
            "names": ["height", "width", "channel"],
        },
        "observation.images.wrist": {
            "dtype": image_dtype,
            "shape": (height, width, 3),
            "names": ["height", "width", "channel"],
        },
    }


class EpisodeWriter:
    def __init__(self, dataset: LeRobotDataset):
        self.dataset = dataset

    @classmethod
    def create(
        cls,
        repo_id: str,
        root: str | Path,
        fps: int,
        features: dict,
        use_videos: bool = True,
    ) -> "EpisodeWriter":
        dataset = LeRobotDataset.create(
            repo_id=repo_id,
            root=root,
            fps=fps,
            features=features,
            robot_type="piper",
            use_videos=use_videos,
            image_writer_threads=4,
            vcodec="h264",
        )
        return cls(dataset)

    def add(self, sample: SynchronizedSample, task: str, episode_timestamp: float) -> None:
        self.dataset.add_frame(
            {
                "observation.state": sample.state,
                "action": sample.action,
                "observation.state_raw": sample.state_raw,
                "action_raw": sample.action_raw,
                "observation.stream_age_s": sample.stream_age_s,
                "observation.camera_age_s": sample.camera_age_s,
                "observation.stream_hz": sample.stream_hz,
                "observation.host_time_s": np.asarray(
                    [sample.host_timestamp, episode_timestamp], dtype=np.float64
                ),
                "observation.images.external": sample.images["external"],
                "observation.images.wrist": sample.images["wrist"],
                "task": task,
            }
        )

    def save_episode(self) -> None:
        self.dataset.save_episode(parallel_encoding=False)

    def discard_episode(self) -> None:
        self.dataset.clear_episode_buffer(delete_images=True)

    def finalize(self) -> None:
        self.dataset.finalize()
