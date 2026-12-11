# check/devices.sh

设备节点检查。脚本：[scripts/check/devices.sh](../../scripts/check/devices.sh)

## 用途

上电后确认系统里出现了 CAN 网卡和两台 USB 相机设备。不配 CAN、不打开相机、不使能机械臂。

## 用法

```bash
scripts/check/devices.sh
scripts/check/devices.sh --help
```

## 选项

| 选项 | 说明 |
|---|---|
| `-h, --help` | 显示帮助并退出 |

## 检查项

| # | 检查 | 通过判据 |
|---|---|---|
| 1 | CAN 网卡 | `ip -br link show type can` 至少一块 |
| 2 | USB 相机设备 | `v4l2-ctl --list-devices` 至少 2 台（按物理设备分组，不看 by-id 链接） |

by-id 是节点级命名，可能包含 metadata，也会在 RealSense 上撞名，不能用来数相机。
这里只确认“设备出现”，两路是否彩色由 [03_硬件信息](../00_环境配置/03_硬件信息.md) 的格式检查确认。

## 人工确认

脚本不能判定以下 4 项，必须逐条确认：

1. 急停按钮可用，工作空间内无人；
2. 机械臂固定牢靠；
3. 上电顺序：先从臂、再主臂，已等待数秒；
4. 主从角色已由原厂程序设好（本仓不设置角色）。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 两项检查通过 |
| 1 | 缺少 CAN 网卡或 USB 相机设备 |

## 示例

```bash
ip -br link show type can
v4l2-ctl --list-devices
scripts/check/devices.sh
```

## 失败处理

- 没有 CAN 网卡 → USB-CAN 是否插好、`lsusb`、`ethtool -i can0`；
- USB 相机少于两台 → 相机未上电、USB 供电不足；用 `v4l2-ctl --list-devices` 看实际识别到几台；
- 缺少 `v4l2-ctl` → 安装 `v4l-utils`；
- 只有一条臂有反应 → 上电顺序反了或主从角色未设置。

## 所属步骤

[00_环境配置/02_组装与上电](../00_环境配置/02_组装与上电.md)
