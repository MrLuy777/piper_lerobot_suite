"""真实硬件冒烟测试：被动 probe 3 秒，确认 CAN 与两路相机同步正常。

**这也是给用户看的 probe 范例**，可以照下面步骤手动执行：

1. 确认急停按钮可用、机械臂工作空间内无人、机械臂固定牢靠；
2. 确认 CAN 已 up（速率以硬件手册为准），两路相机设备存在且命名稳定；
3. 准备本机配置：

   ```bash
   cp configs/cameras.example.toml configs/cameras.toml
   cp configs/local.env.example configs/local.env
   # 按本机设备修改两个文件
   ```

4. 手动执行（设备路径取 cameras.toml 的 external/wrist，不要手写 /dev/videoN）：

   ```bash
   piper-collect probe --can can0 --duration 3 \
     --external-camera "<cameras.toml 中 external.path>" \
     --wrist-camera "<cameras.toml 中 wrist.path>"
   ```

5. 输出 JSON 含 ``"valid": true`` 且退出码为 0，说明 4 路 CAN 流都有正 Hz、
   时间戳新鲜、两路相机偏斜小于 80ms。

probe 期间需要小幅带动 leader 的关节和夹爪：leader 完全不动时没有控制帧，
action 流为 0 Hz，probe 会判失败（退出码 2）。

probe 是只读的：``ConnectPort(piper_init=False)``，不使能机械臂、不改主从。
缺少 ``configs/cameras.toml`` 或 ``configs/local.env`` 时本测试自动 skip；
CI 用 ``pytest -m "not hardware"`` 排除。
"""

import json
import subprocess

import pytest

from conftest import (
    capture_settings,
    load_cameras_config,
    load_local_env,
    piper_collect_command,
    repo_root,
)


@pytest.mark.hardware
def test_probe_reports_valid_streams() -> None:
    """probe 必须报 valid；失败=某路 CAN 为 0 Hz、相机打不开或偏斜超限，看 stderr 定位。"""
    cameras = capture_settings(load_cameras_config())
    local_env = load_local_env()
    can = local_env.get("PIPER_CAN", "can0") or "can0"
    fps = int(local_env.get("PIPER_FPS", "10"))

    command = [
        *piper_collect_command(),
        "probe",
        "--can",
        can,
        "--duration",
        "3",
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

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=180,
        cwd=repo_root(),
    )

    assert result.returncode == 0, (
        f"probe 失败（退出码 {result.returncode}）: {' '.join(command)}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert '"valid": true' in result.stdout, (
        f"probe 输出没有 \"valid\": true：\n{result.stdout}"
    )

    report = _parse_report(result.stdout)
    if report is not None:
        assert report.get("valid") is True, f"probe 报告无效: {report}"


def _parse_report(stdout: str) -> dict | None:
    """尽力从输出里取出 JSON（SDK 可能先打印几行日志）。"""
    start = stdout.find("{")
    if start < 0:
        return None
    try:
        return json.loads(stdout[start:])
    except json.JSONDecodeError:
        return None
