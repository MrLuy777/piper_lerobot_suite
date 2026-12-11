# check/devices.sh

设备节点检查。脚本：[scripts/check/devices.sh](../../scripts/check/devices.sh)

## 用途

上电后确认系统里出现了 CAN 网卡和两路相机节点。不配 CAN、不打开相机、不使能机械臂。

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
| 2 | 相机 by-id 链接 | `/dev/v4l/by-id/` 下至少两条 |

by-id 有链接不代表都是彩色节点：深度/IR/metadata 也可能有链接，是否彩色在看画面那步确认。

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
| 1 | 缺少 CAN 网卡或相机节点 |

## 示例

```bash
ip -br link show type can
ls -l /dev/v4l/by-id/
scripts/check/devices.sh
```

## 失败处理

- 没有 CAN 网卡 → USB-CAN 是否插好、`lsusb`、`ethtool -i can0`；
- by-id 少于两条 → 相机未上电、USB 供电不足，重插后重查；
- 只有一条臂有反应 → 上电顺序反了或主从角色未设置。

## 所属步骤

[00_环境配置/02_组装与上电](../00_环境配置/02_组装与上电.md)
