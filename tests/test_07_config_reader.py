"""config_reader.py 的行为契约：KEY=VALUE 输出、校验失败退出码。"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READER = ROOT / "scripts" / "lib" / "config_reader.py"


def run_reader(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(READER), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def parse_output(stdout: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in stdout.splitlines():
        key, _, value = line.partition("=")
        values[key] = value
    return values


def test_cameras_example_outputs_expected_keys() -> None:
    """示例配置能解析出 5 个 CAM_* 键；设备节点不存在时 --allow-missing 只警告。"""
    result = run_reader("cameras", str(ROOT / "configs" / "cameras.example.toml"), "--allow-missing")
    assert result.returncode == 0, result.stderr
    values = parse_output(result.stdout)
    assert set(values) == {"CAM_EXT", "CAM_WRI", "CAM_WIDTH", "CAM_HEIGHT", "CAM_FPS"}
    assert values["CAM_WIDTH"] == "640"
    assert values["CAM_HEIGHT"] == "480"
    assert values["CAM_FPS"] == "30"


def test_cameras_mismatched_sections_are_rejected(tmp_path: Path) -> None:
    """两段取图参数不一致必须退出 3。"""
    config = tmp_path / "cameras.toml"
    config.write_text(
        "[external]\npath=\"/dev/null\"\nwidth=640\nheight=480\nfps=30\n"
        "[wrist]\npath=\"/dev/null\"\nwidth=320\nheight=480\nfps=30\n",
        encoding="utf-8",
    )
    result = run_reader("cameras", str(config), "--allow-missing")
    assert result.returncode == 3, result.stderr
    assert "不一致" in result.stderr


def test_task_outputs_expected_keys() -> None:
    """tasks.yaml 的 pickcube 能解析出 5 个 TASK_* 键。"""
    result = run_reader("task", str(ROOT / "configs" / "tasks.yaml"), "pickcube")
    assert result.returncode == 0, result.stderr
    values = parse_output(result.stdout)
    assert values["TASK_NAME"] == "pickcube"
    assert values["TASK_REGIONS_CSV"] == "left,center,right"
    assert float(values["TASK_EPISODE_SECONDS"]) > 0


def test_unknown_task_exits_4() -> None:
    """未知任务退出 4，并在 stderr 列出可用任务。"""
    result = run_reader("task", str(ROOT / "configs" / "tasks.yaml"), "nope")
    assert result.returncode == 4
    assert "pickcube" in result.stderr
