"""pytest 公共辅助：仓库路径、本地硬件配置、CLI 入口，以及运行时的用例追踪输出。

`hardware` marker 已在 `pyproject.toml` 的 `[tool.pytest.ini_options]` 中注册，
这里不重复注册，只提供：

- ``repo_root()``：仓库根目录
- ``load_cameras_config()``：读 ``configs/cameras.toml``，缺失时 skip
- ``capture_settings()``：把 ``[external]/[wrist]`` 归一成 probe/record 参数
- ``load_local_env()``：读 ``configs/local.env``，缺失时 skip
- ``piper_collect_command()`` / ``piper_check_command()``：优先用已安装的
  console script，否则回退到 ``python -m ...``，保证 ``uv run pytest`` 与
  裸解释器（已安装本包）下都能工作。
- 用例追踪：每个用例开跑前打印 ``[RUN ]`` 与它验证什么，全部跑完后打印
  ``[PASS]/[FAIL]/[SKIP]`` 汇总；失败时额外打印异常信息与「指向」（取自用例
  docstring 的 ``失败=...``）。不需要时设 ``PIPER_TEST_TRACE=0`` 恢复紧凑输出。

``configs/cameras.toml`` 的格式与 ``configs/cameras.example.toml`` 一致：
``[external]`` / ``[wrist]`` 两段，各含 ``path``、``width``、``height``、``fps``
（``fps`` 是相机取图帧率，数据集采样率取 ``local.env`` 的 ``PIPER_FPS``）。
"""

from __future__ import annotations

import os
import shutil
import sys
import tomllib
from pathlib import Path

import pytest

# 失败层 → 文件名，用于汇总时一句话说明“这类失败该怀疑什么”
_LAYERS = {
    "test_00_env.py": "环境层：装错/装重/被遮蔽，与代码无关",
    "test_01_schema.py": "契约层：LeRobot v3.0 字段/dtype 被改",
    "test_02_offline_pipeline.py": "规则层：stale/missing/skew 规则被放宽或收紧",
    "test_piper_collect.py": "实现层：vendored 采集器或 CLI 被改坏",
    "test_sampling_timing.py": "时序层：采样/预览/reset 时序补丁被破坏",
    "test_10_hardware_probe.py": "硬件层：CAN/相机/接线",
    "test_11_hardware_record.py": "硬件层：采集→落盘→校验闭环",
}

_TRACE_ENABLED = os.environ.get("PIPER_TEST_TRACE", "1") not in {"", "0", "false", "False"}

_purpose: dict[str, str] = {}
_results: dict[str, dict] = {}
_order: list[str] = []
_deselected = 0
_terminal = None


def _terminal_reporter(config):
    global _terminal
    if _terminal is None:
        _terminal = config.pluginmanager.getplugin("terminalreporter")
    return _terminal


def _purpose_of(item) -> str:
    """取用例 docstring 的第一行：它验证什么、失败说明什么。"""
    func = getattr(item, "function", None) or getattr(item, "obj", None)
    doc = (getattr(func, "__doc__", None) or "").strip()
    return doc.splitlines()[0].strip() if doc else ""


def _layer_of(nodeid: str) -> str:
    filename = Path(nodeid.split("::", 1)[0]).name
    return _LAYERS.get(filename, "未知层")


def _report_reason(report) -> str:
    """从 report 里取一句“为什么失败/为什么跳过”。"""
    longrepr = getattr(report, "longrepr", None)
    if isinstance(longrepr, tuple) and len(longrepr) == 3:
        return str(longrepr[2]).strip()
    crash = getattr(longrepr, "reprcrash", None)
    message = getattr(crash, "message", None)
    if message:
        # reprcrash.message 对带 msg 的 assert 会是两行，只留第一行给汇总表
        return message.strip().splitlines()[0].strip()
    text = str(longrepr or "").strip()
    return text.splitlines()[-1] if text else "无附加信息，见上方 traceback"


def _hint_of(purpose: str) -> str:
    """docstring 里的“失败=...”就是失败指向。"""
    if "失败=" in purpose:
        return purpose.split("失败=", 1)[1].strip()
    return purpose or "见上方 traceback"


def pytest_collection_modifyitems(session, config, items):
    """记录每个用例的 nodeid 与验证目标，供 logstart/summary 使用。"""
    global _deselected
    _terminal_reporter(config)
    _purpose.clear()
    _results.clear()
    _order.clear()
    _deselected = 0
    for item in items:
        _order.append(item.nodeid)
        _purpose[item.nodeid] = _purpose_of(item)


def pytest_deselected(items):
    global _deselected
    _deselected = len(items)


def pytest_runtest_logstart(nodeid, location):
    """开跑前打印：哪个用例、验证什么。"""
    if not _TRACE_ENABLED or _terminal is None:
        return
    purpose = _purpose.get(nodeid, "")
    line = f"[RUN ] {nodeid}"
    if purpose:
        line += f"\n       验证: {purpose}"
    _terminal.write_line(line, cyan=True)


def pytest_runtest_logreport(report):
    """收集每个用例的最终结果与原因（setup/call/teardown 只留最严重的一次）。"""
    if report.when not in {"setup", "call", "teardown"}:
        return
    entry = _results.setdefault(report.nodeid, {"outcome": None, "duration": 0.0, "reason": ""})
    duration = getattr(report, "duration", 0.0) or 0.0
    entry["duration"] = max(entry["duration"], duration)

    if report.when == "call":
        if report.failed:
            entry["outcome"] = "failed"
            entry["reason"] = _report_reason(report)
        elif report.skipped:
            entry["outcome"] = "skipped"
            entry["reason"] = _report_reason(report)
        else:
            entry["outcome"] = "passed"
    elif report.when == "setup":
        if report.failed:
            entry["outcome"] = "failed"
            entry["reason"] = _report_reason(report)
        elif report.skipped:
            entry["outcome"] = "skipped"
            entry["reason"] = _report_reason(report)
    elif report.when == "teardown" and report.failed:
        entry["outcome"] = "failed"
        entry["reason"] = _report_reason(report)


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """跑完后打印逐用例汇总：结果 + 验证目标 +（失败时）原因与指向。"""
    if not _TRACE_ENABLED:
        return

    rows = [nodeid for nodeid in _order if _results.get(nodeid, {}).get("outcome")]
    if not rows:
        return

    terminalreporter.write_sep("=", "用例结果", bold=True)
    counts = {"passed": 0, "failed": 0, "skipped": 0}
    for nodeid in rows:
        entry = _results[nodeid]
        outcome = entry["outcome"]
        counts[outcome] = counts.get(outcome, 0) + 1
        purpose = _purpose.get(nodeid, "")

        if outcome == "passed":
            terminalreporter.write_line(f"[PASS] {nodeid}  {entry['duration']:.2f}s", green=True)
        elif outcome == "skipped":
            terminalreporter.write_line(
                f"[SKIP] {nodeid}  原因: {entry['reason']}", yellow=True
            )
        else:
            terminalreporter.write_line(
                f"[FAIL] {nodeid}  {entry['duration']:.2f}s  （{_layer_of(nodeid)}）", red=True
            )
            terminalreporter.write_line(f"       验证: {purpose}", red=True)
            terminalreporter.write_line(f"       原因: {entry['reason']}", red=True)
            terminalreporter.write_line(f"       指向: {_hint_of(purpose)}", red=True)

    terminalreporter.write_line("")
    summary = (
        f"合计: {counts['passed']} passed / {counts['failed']} failed / "
        f"{counts['skipped']} skipped / {_deselected} deselected"
    )
    terminalreporter.write_line(summary, bold=True)
    if _deselected:
        terminalreporter.write_line(
            f"       （{_deselected} 个 deselected 是真机用例，用 scripts/test.sh -m hardware 才跑）"
        )
    if counts["failed"]:
        terminalreporter.write_line(
            "       失败时上面有「原因」和「指向」；完整 traceback 在 FAILURES 段。", red=True
        )


def repo_root() -> Path:
    """返回仓库根目录（``tests/`` 的上一级）。"""
    return Path(__file__).resolve().parents[1]


def load_cameras_config() -> dict:
    """读取 ``configs/cameras.toml``；文件不存在时跳过当前测试。"""
    path = repo_root() / "configs" / "cameras.toml"
    if not path.is_file():
        pytest.skip(f"缺少相机配置 {path}（可从 configs/cameras.example.toml 复制）")
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    missing = [name for name in ("external", "wrist") if name not in config]
    if missing:
        pytest.fail(f"{path} 缺少段落: {', '.join(missing)}（对照 cameras.example.toml）")
    return config


def capture_settings(config: dict) -> dict:
    """把 ``[external]/[wrist]`` 归一成采集子进程需要的参数。"""
    try:
        external = config["external"]
        wrist = config["wrist"]
        settings = {
            "external": str(external["path"]),
            "wrist": str(wrist["path"]),
            "width": int(external["width"]),
            "height": int(external["height"]),
            "camera_fps": int(external["fps"]),
        }
    except (KeyError, TypeError, ValueError) as error:
        pytest.fail(f"configs/cameras.toml 字段不完整或类型不对: {error!r}")

    for key in ("width", "height", "fps"):
        if external[key] != wrist[key]:
            pytest.fail(
                f"external 与 wrist 的 {key} 不一致，采集器只接受一组取图参数"
            )
    return settings


def load_local_env() -> dict[str, str]:
    """读取 ``configs/local.env`` 的 KEY=VALUE；文件不存在时跳过当前测试。"""
    path = repo_root() / "configs" / "local.env"
    if not path.is_file():
        pytest.skip(f"缺少本地环境文件 {path}（可从 configs/local.env.example 复制）")
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def piper_collect_command() -> list[str]:
    """返回调用 ``piper-collect`` 的命令前缀。"""
    executable = shutil.which("piper-collect")
    if executable:
        return [executable]
    return [sys.executable, "-m", "piper_collect"]


def piper_check_command() -> list[str]:
    """返回调用 ``piper-check`` 的命令前缀。"""
    executable = shutil.which("piper-check")
    if executable:
        return [executable]
    return [sys.executable, "-m", "piper_collect.check"]
