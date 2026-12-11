"""训练入口垫片：让 lerobot 的指标行打印精确步数，其余行为与 `lerobot-train` 完全一致。

docs: docs/命令参考/run-train-act.md

为什么需要它：`MetricsTracker.__str__` 用 `format_big_number(self.steps)`，默认 `precision=0`，
1200 / 1600 / 2000 / 2400 全都显示成 `1K` / `2K`，日志无法和 checkpoint 目录（精确 6 位）对账。

做法：`lerobot.utils.logging_utils` 里写的是 `from lerobot.utils.utils import format_big_number`，
所以替换**该模块内**的这一个名字即可。只影响 step / smpl / ep 三个显示字段，
不动上游任何文件，也不影响其他模块对 `format_big_number` 的使用。

用法与 lerobot-train 相同：
    train_entry.py --config_path=<resolved_config.yaml>
"""

from __future__ import annotations

import lerobot.utils.logging_utils as logging_utils


def _exact(value: object, precision: int = 0) -> str:
    """与上游同签名，但只做定点格式化，不做 K/M 单位缩写。"""
    return f"{value:.{precision}f}"


logging_utils.format_big_number = _exact

# 补丁必须在导入入口之前生效，故这里做延迟导入
from lerobot.scripts.lerobot_train import main  # noqa: E402

if __name__ == "__main__":
    main()
