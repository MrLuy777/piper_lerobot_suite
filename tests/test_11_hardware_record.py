"""真实硬件采集范例：录 1 集 5 秒，随后用 ``piper-check`` 校验并清理。

**这也是给用户看的采集范例**，完整流程：

```bash
# 设备路径以 configs/cameras.toml 的 external/wrist 为准，不要手写 /dev/videoN

# 1. 先 probe，确认 4 路 CAN 流与两路相机都正常
piper-collect probe --can can0 --duration 3 \
  --external-camera "<external.path>" --wrist-camera "<wrist.path>"

# 2. 录 1 集 5 秒（交互式：preflight 通过后回车开始，录完输入 s 保存）
piper-collect record --can can0 --root captures/2026-12-10-smoke \
  --repo-id local/piper_smoke --episodes 1 --goal-sequence center \
  --episode-seconds 5 \
  --external-camera "<external.path>" --wrist-camera "<wrist.path>"

# 3. 校验（0 退出码且 issues 为空才算通过）
piper-check captures/2026-12-10-smoke --expect-episodes 1
```

本测试用 stdin 自动回答交互：第一个回车开始，录完输入 ``s`` 保存。
开始采集前最多等 60 秒 preflight，需要有人小幅带动 leader 的关节与夹爪，
让 action 流保持正 Hz；无人操作时 record 会在 preflight 超时后失败。

采集只读 CAN，不使能机械臂；开始前必须确认急停可用、工作空间无人。

缺少 ``configs/cameras.toml`` 或 ``configs/local.env`` 时自动 skip；
CI 用 ``pytest -m "not hardware"`` 排除。
"""

import json
import shutil
import subprocess

import pytest

from conftest import (
    capture_settings,
    load_cameras_config,
    load_local_env,
    piper_check_command,
    piper_collect_command,
    repo_root,
)


@pytest.mark.hardware
def test_record_one_episode_and_validate(tmp_path) -> None:
    """录 1 集 5s 后 piper-check 必须通过；失败=采集→落盘→校验闭环坏，先看 preflight 是否超时。"""
    cameras = capture_settings(load_cameras_config())
    local_env = load_local_env()
    can = local_env.get("PIPER_CAN", "can0") or "can0"
    fps = int(local_env.get("PIPER_FPS", "10"))

    root = tmp_path / "dataset"
    record_command = [
        *piper_collect_command(),
        "record",
        "--can",
        can,
        "--root",
        str(root),
        "--repo-id",
        "local/piper_hardware_smoke",
        "--episodes",
        "1",
        "--goal-sequence",
        "center",
        "--episode-seconds",
        "5",
        "--external-camera",
        cameras["external"],
        "--wrist-camera",
        cameras["wrist"],
        "--width",
        str(cameras["width"]),
        "--height",
        str(cameras["height"]),
        "--fps",
        str(fps),
        "--camera-fps",
        str(cameras["camera_fps"]),
    ]

    try:
        record = subprocess.run(
            record_command,
            input="\ns\n",
            capture_output=True,
            text=True,
            timeout=300,
            cwd=repo_root(),
        )
        assert record.returncode == 0, (
            f"record 失败（退出码 {record.returncode}）: {' '.join(record_command)}\n"
            f"stdout:\n{record.stdout}\nstderr:\n{record.stderr}"
        )

        check_command = [*piper_check_command(), str(root), "--expect-episodes", "1"]
        check = subprocess.run(
            check_command,
            capture_output=True,
            text=True,
            timeout=120,
            cwd=repo_root(),
        )
        assert check.returncode == 0, (
            f"piper-check 未通过（退出码 {check.returncode}）: {' '.join(check_command)}\n"
            f"stdout:\n{check.stdout}\nstderr:\n{check.stderr}"
        )

        report = _parse_report(check.stdout)
        if report is not None:
            assert report.get("episodes") == 1, f"预期 1 集: {report}"
            assert report.get("issues") == [], f"数据集有问题: {report}"
    finally:
        shutil.rmtree(root, ignore_errors=True)
        assert not root.exists()


def _parse_report(stdout: str) -> dict | None:
    """尽力从输出里取出 JSON（SDK/LeRobot 可能先打印几行日志）。"""
    start = stdout.find("{")
    if start < 0:
        return None
    try:
        return json.loads(stdout[start:])
    except json.JSONDecodeError:
        return None
