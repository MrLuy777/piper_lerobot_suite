"""无硬件环境自检：Python、lerobot、包来源、依赖清理、piper_sdk。

这些断言对应技术约束，任何一条失败都说明环境装错了，而不是代码逻辑错。
"""

import importlib.metadata
import importlib.util
import sys
from pathlib import Path


def test_python_is_311() -> None:
    """解释器必须是 3.11；失败=activate.sh 没生效或 .venv 被别的 Python 建。"""
    assert sys.version_info[:2] == (3, 11), (
        f"需要 Python 3.11（.python-version 固定），当前 {sys.version.split()[0]}"
    )


def test_lerobot_version_is_044() -> None:
    """lerobot 必须钉在 0.4.4；失败=被升降级或被 pip 覆盖。"""
    import lerobot

    assert lerobot.__version__ == "0.4.4", (
        f"需要 lerobot==0.4.4，当前 {lerobot.__version__}"
    )


def test_motors_bus_base_is_available() -> None:
    """依赖 MotorsBusBase；失败=lerobot 版本或接口变了。"""
    from lerobot.motors import motors_bus

    assert hasattr(motors_bus, "MotorsBusBase"), (
        "lerobot.motors.motors_bus.MotorsBusBase 不存在"
    )


def test_wego_piper_plugin_is_removed() -> None:
    """已决定直连 piper_sdk，不再依赖 lerobot-robot-wego-piper（避免 OpenCV 双版本冲突）。"""
    try:
        version = importlib.metadata.version("lerobot-robot-wego-piper")
    except importlib.metadata.PackageNotFoundError:
        return
    raise AssertionError(f"lerobot-robot-wego-piper ({version}) 不应再安装")


def test_pyyaml_is_available() -> None:
    """配置解析显式依赖 pyyaml。"""
    import yaml

    assert hasattr(yaml, "safe_load")


def test_piper_suite_comes_from_this_repo() -> None:
    """piper_suite 必须来自本仓 src/；失败=同名包遮蔽或未 sync。"""
    spec = importlib.util.find_spec("piper_suite")
    assert spec is not None and spec.origin is not None, (
        "piper_suite 未安装；先执行 uv sync"
    )
    origin = Path(spec.origin).resolve()
    expected = (Path(__file__).resolve().parents[1]
                / "src" / "piper_suite" / "__init__.py").resolve()
    assert origin == expected, (
        f"piper_suite 来自 {origin}，不是本仓的 {expected}"
    )


def test_piper_collect_comes_from_this_repo() -> None:
    """过渡期 piper_collect 必须来自本仓 src/；失败=同名包遮蔽。"""
    spec = importlib.util.find_spec("piper_collect")
    assert spec is not None and spec.origin is not None, (
        "piper_collect 未安装；先执行 uv sync"
    )
    origin = Path(spec.origin).resolve()
    expected = (Path(__file__).resolve().parents[1]
                / "src" / "piper_collect" / "__init__.py").resolve()
    assert origin == expected, (
        f"piper_collect 来自 {origin}，不是本仓的 {expected}"
    )


def test_piper_sdk_has_version_metadata() -> None:
    """piper-sdk 必须留下版本证据；失败=以源码路径方式装、缺 dist-info。"""
    import piper_sdk

    version = getattr(piper_sdk, "__version__", None)
    if version is None:
        version = importlib.metadata.version("piper-sdk")
    assert version, "piper_sdk 既没有 __version__ 也没有 dist 元数据"
