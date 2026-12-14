# 00 环境配置

## 阶段目标

把“裸机 + 两臂 + 两相机”变成“软件能跑、设备就绪、CAN 健康”，之后的采集才有意义。

## 步骤

| # | 文档 | 验收脚本 | 通过判据 |
|---|---|---|---|
| 1 | [01_软件环境](01_软件环境.md) | `scripts/check/env.sh` | Python 3.11 / `lerobot==0.4.4` / `piper_suite` / `pyyaml` / `piper-sdk` / `PYTHONPATH` 全部 `PASS` |
| 2 | [02_组装与上电](02_组装与上电.md) | `scripts/check/devices.sh` | CAN 网卡存在 + USB 相机设备 ≥2 台；人工 4 项 |
| 3 | [03_硬件信息](03_硬件信息.md) | `scripts/check/config.sh` | `configs/machine.toml` 校验 `PASS`（设备节点存在且字段合法） |
| 4 | [04_CAN链路](04_CAN链路.md) | `scripts/check/can.sh` | `state UP`、`bitrate 1000000`、`ERROR-ACTIVE` |

## 阶段出口判据

`scripts/check/can.sh` 退出码 0，且 `scripts/check/config.sh` 退出码 0。两条都过才进入
[01_数据采集](../01_数据采集/README.md)。

## 失败时先查什么

- 软件：`which python`、`uv.lock` 与 `pyproject.toml` 是否同步；
- 设备：`lsusb`、`v4l2-ctl --list-devices`、`ip -br link show type can`；
- 配置：`configs/machine.example.toml` 与本机 `configs/machine.toml` 的差异（`piper-suite check config` 会校验字段与设备节点）。
