# Vendored 代码说明

本仓把 `piper_collect` 采集器直接放入 `src/`，而不是作为第三方依赖安装。
下表是唯一的对账依据，同步上游后必须更新。

| 项目 | 内容 |
| --- | --- |
| 来源 | `piper-single-can-collection`（上游目录 `../piper-collection/piper_collect`） |
| 上游版本 | 0.1.0 |
| vendored 日期 | 2026-12-10 |
| 本地改动 | 只在 `src/piper_collect/__init__.py` 加三行常量，其余逐字一致 |
| 回归测试 | `tests/test_piper_collect.py`、`tests/test_sampling_timing.py` 原样搬入 |
| 许可 | 上游未附 LICENSE 文件；本仓以 Apache-2.0 分发，详见 `NOTICE` |

## 为什么 vendored

1. **依赖冲突**：上游包声明 `lerobot==0.4.3`，而 `lerobot_robot_wego_piper==0.3.1`
   需要 `lerobot==0.4.4`（0.4.4 才有 `lerobot.motors.motors_bus.MotorsBusBase`）。
   若把上游包作为依赖，uv 的解析结果会把 lerobot 降级，插件随之失效。
2. **契约稳定**：只读 CAN 采样、200ms/80ms 同步规则与数据集 schema 是本仓的
   核心契约，固定在同一棵树里才能复现与审计。
3. **可审计**：vendored 仅 7 个 .py（约 800 行），且有上游回归测试兜底。

`lerobot-robot-wego-piper` 由 PyPI 正常安装，不在 vendored 范围内。

## 如何同步上游

脚本默认只读：不带 `--apply` 时只输出差异，不改任何文件。

```bash
# 1. 只读比对（默认；逐文件 diff 输出到 stdout）
bash scripts/tools/sync_upstream.sh ../piper-collection

# 2. 审核输出，确认没有意外改动（尤其 cli.py / core.py 的时序规则）

# 3. 采纳：逐字覆盖 7 个源文件与 2 个测试，并补回 __init__.py 的三行常量
bash scripts/tools/sync_upstream.sh ../piper-collection --apply

# 4. 再 diff 一次，更新本表：上游版本、vendored 日期、改动范围
git diff -- src/piper_collect tests

# 5. 跑回归测试（不需要硬件）
scripts/check/env.sh
```

`../piper-collection` 换成上游仓库根；省略参数时用脚本内置的本机默认值。
`--apply` 只做逐字复制，不会自动合并本地改动。若上游版本升级，先核对
`pyproject.toml` 的依赖约束与本表，再决定是否接受新代码。

## 本地改动清单（复核对账用）

当前唯一差别：

```diff
 """Single-CAN Piper demonstration collection."""
+
+__upstream__ = "piper-single-can-collection"
+__upstream_version__ = "0.1.0"
+__vendored_at__ = "2026-12-10"
```

## 保留未改的上游默认值

`src/piper_collect/cli.py` 里的 `DEFAULT_WRIST_CAMERA = "/dev/video5"` 是上游默认值，
本仓**故意不改**（保持 vendored 逐字一致）。`/dev/video5` 在多数机器上不是
可用的彩色节点，所以脚本与文档一律显式传相机参数；设备路径的唯一
配置源是 `configs/cameras.toml`。

## 改动边界

`src/piper_collect/` 下的文件只接受两类改动：**修上游的 bug**，且修完要回灌上游并更新本文件的对账表。
其余需求一律在 `scripts/` 层适配，不改 vendored 代码。

已按此规则拒绝的两例：

| 需求 | 为什么不做 | 替代做法 |
|---|---|---|
| 给 `record` 加 `--success`，控制 `piper_episodes.jsonl` 的 `success` | 只是把上游硬编码的常量导出来；回灌收益低，长期分叉成本高 | 接受 `success` 恒 `true`：失败示范按 `r` 重录、不落盘。真需要时走上游 PR，再同步回来 |
| 改 `DEFAULT_WRIST_CAMERA` 绕开 `/dev/video5` | 属于本机偏好，不是上游错误 | 由 `configs/cameras.toml` 配置，脚本与文档显式传参 |

判断口径一句话：**改的是上游的错误，还是本机的偏好？** 前者回灌，后者留在 `scripts/` 与 `configs/`。
