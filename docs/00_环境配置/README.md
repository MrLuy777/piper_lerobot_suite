# 00 环境配置

## 阶段目标

把“裸机 + 两臂 + 两相机”变成“软件能跑、设备就绪、CAN 健康”，之后的采集才有意义。

## 步骤

| # | 文档 | 验收脚本 | 通过判据 |
|---|---|---|---|
| 1 | [01_软件环境](01_软件环境.md) | `scripts/check/software.sh` | 12 项 `PASS`（11 项工具链 + 1 项环境层用例） |
| 2 | [02_组装与上电](02_组装与上电.md) | `scripts/check/devices.sh` | CAN 网卡存在 + 两条 `-video-index0`；人工 4 项 |
| 3 | [03_硬件信息](03_硬件信息.md) | `scripts/check/config.sh` | 两份配置 `PASS` + 配置层 4 条用例全绿 |
| 4 | [04_CAN链路](04_CAN链路.md) | `scripts/check/can.sh` | `state UP`、`bitrate 1000000`、`ERROR-ACTIVE` |

## 阶段出口判据

`scripts/check/can.sh` 退出码 0，且 `scripts/check/config.sh` 退出码 0。两条都过才进入
[01_数据采集](../01_数据采集/README.md)。

## 失败时先查什么

- 软件：`which python`、`uv.lock` 与 `pyproject.toml` 是否同步；
- 设备：`lsusb`、`ls -l /dev/v4l/by-id/`、`ip -br link show type can`；
- 配置：`configs/*.example` 与本机值的差异（`scripts/check/config.sh` 会逐项打印）。
