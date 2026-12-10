import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from piper_collect import cli
from piper_collect.cli import _read_sample
from piper_collect.core import CameraFrame, RawArmFrame, SampleSynchronizer


class TestSamplingTiming(unittest.TestCase):
    def sample(self, camera_delay=0.0, preview_delay=0.0, stale=False):
        clock = [10.0]
        image = np.zeros((2, 2, 3), dtype=np.uint8)

        class Future:
            def result(self):
                clock[0] = max(clock[0], 10.0 + camera_delay)
                return CameraFrame(image=image, timestamp=clock[0])

        class Executor:
            def submit(self, _read):
                return Future()

        class Camera:
            def read(self):
                raise AssertionError('The fake executor supplies camera results')

        class Source:
            def read(self):
                stamp = 10.0 if stale else clock[0]
                return RawArmFrame(
                    state_joints=[0] * 6, state_gripper=0,
                    action_joints=[0] * 6, action_gripper=0,
                    state_joint_timestamp=stamp, state_gripper_timestamp=stamp,
                    action_joint_timestamp=stamp, action_gripper_timestamp=stamp,
                    state_joint_hz=200, state_gripper_hz=200,
                    action_joint_hz=200, action_gripper_hz=200,
                )

        class Preview:
            def show(self, _frames):
                clock[0] += preview_delay

        with patch('piper_collect.cli.time.time', side_effect=lambda: clock[0]):
            return _read_sample(
                Source(), {'external': Camera(), 'wrist': Camera()},
                Executor(), SampleSynchronizer(), Preview(),
            )

    def test_camera_wait_does_not_make_continuous_feedback_look_stale(self):
        sample = self.sample(camera_delay=0.35)
        self.assertAlmostEqual(sample.stream_age_s[0], 0.0)
        self.assertAlmostEqual(sample.host_timestamp, 10.35)

    def test_preview_delay_is_not_added_to_saved_sample_age(self):
        sample = self.sample(preview_delay=0.35)
        self.assertAlmostEqual(sample.stream_age_s[0], 0.0)
        self.assertAlmostEqual(sample.host_timestamp, 10.0)

    def test_actual_stale_feedback_is_still_rejected(self):
        with self.assertRaisesRegex(RuntimeError, 'stale stream: state_joints'):
            self.sample(camera_delay=0.35, stale=True)

    def test_record_revalidates_devices_after_scene_reset_before_capture(self):
        events = []

        class Writer:
            dataset = SimpleNamespace(episode_buffer={'size': 0})

            def save_episode(self):
                events.append('save')

            def finalize(self):
                events.append('finalize')

        def user_input(_prompt):
            events.append('input')
            return 's'

        with TemporaryDirectory() as tmp:
            args = SimpleNamespace(
                root=Path(tmp) / 'new_dataset', preview=False, repo_id='local/test',
                fps=10, height=2, width=2, episodes=1, episode_seconds=1, task='demo',
            )
            with patch.object(cli, '_open_devices', return_value=(object(), {})), \
                 patch.object(cli, '_close_devices'), \
                 patch.object(cli, '_write_collection_spec'), \
                 patch.object(cli, '_append_episode_annotation'), \
                 patch.object(cli.EpisodeWriter, 'create', return_value=Writer()), \
                 patch.object(cli, '_wait_for_valid_sample', side_effect=lambda *a, **k: events.append('ready')), \
                 patch.object(cli, 'capture_frames', side_effect=lambda *a, **k: events.append('capture')), \
                 patch('builtins.input', side_effect=user_input):
                self.assertEqual(cli._run_record(args, {'goal_sequence': ['center']}), 0)
        ready_between_input_and_capture = events[events.index('input') + 1:events.index('capture')]
        self.assertIn('ready', ready_between_input_and_capture)


if __name__ == '__main__':
    unittest.main()
