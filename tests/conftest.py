"""pytest 公共辅助：运行时的用例追踪输出。

仓库只保留离线用例（环境 / schema / 同步规则 / 采集器 / 时序）。真机验证不走 pytest：
按 `docs/00_环境配置/` 的步骤配好硬件后，用 `scripts/check/probe.sh`、`scripts/run/record.sh`、
`scripts/check/dataset.sh`。

追踪行为：每个用例开跑前打印 ``[RUN ]`` 与它验证什么，全部跑完后打印
``[PASS]/[FAIL]/[SKIP]`` 汇总；失败时额外打印异常信息与「指向」（取自用例
docstring 的 ``失败=...``）。不需要时设 ``PIPER_TEST_TRACE=0`` 恢复紧凑输出。
"""

import os
from pathlib import Path

# 失败层 → 文件名，用于汇总时一句话说明“这类失败该怀疑什么”
_LAYERS = {
    "test_00_env.py": "环境层：装错/装重/被遮蔽，与代码无关",
    "test_suite_foundation.py": "基础契约层：specs/errors/configs schema 或路径解析被改坏",
    "test_suite_hardware.py": "硬件隔离层：CAN/相机只读连接、安全限幅或硬件自检逻辑被改坏",
    "test_suite_camera_ref.py": "相机基准层：ArUco 基准登记、偏移估计与分级判定被改坏",
    "test_suite_adapter.py": "适配器层：PiperFollower 8路观测/安全包络/动作夹紧被改坏",
    "test_suite_data.py": "数据层：3路同步/LeRobot v3.0 写入/校验/合并/切分被改坏",
    "test_suite_pipeline.py": "流程层：训练/烟测/离线评估/回放/推理主链路被改坏",
    "test_suite_cli.py": "命令行层：piper-suite 子命令路由、延迟加载或退出码被改坏",
    "test_suite_scripts.py": "入口层：scripts/ 薄壳脚本或 docs 引用漂移",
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
            f"       （{_deselected} 个用例被 -m/-k 过滤；仓库不含真机用例，真机验证用 scripts/check/probe.sh）"
        )
    if counts["failed"]:
        terminalreporter.write_line(
            "       失败时上面有「原因」和「指向」；完整 traceback 在 FAILURES 段。", red=True
        )
