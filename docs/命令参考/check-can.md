# check/can.sh

CAN 链路检查。脚本：[scripts/check/can.sh](../../scripts/check/can.sh)

## 用途

确认接口存在、`state UP`、`bitrate 1000000`、控制器 `ERROR-ACTIVE`。只执行 `ip` 查询，
不 up/down、不改比特率。

## 用法

```bash
scripts/check/can.sh
scripts/check/can.sh --can can0
scripts/check/can.sh --help
```

## 选项

| 选项 | 说明 |
|---|---|
| `--can <名称>` | CAN 接口，默认读取 `configs/machine.toml`（缺省回退 `can0`） |
| `-h, --help` | 显示帮助并退出 |

## 判据

三条全部满足才算通过：

| 项 | 期望 |
|---|---|
| 接口状态 | `state UP` |
| 比特率 | `bitrate 1000000` |
| 控制器状态 | `can state ERROR-ACTIVE` |

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 链路健康 |
| 1 | 接口缺失 / 未 UP / 比特率不对 / 控制器异常 |

## 示例

```bash
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000
sudo ip link set can0 up
scripts/check/can.sh
```

## 失败处理

- 接口不存在 → USB-CAN 没插好或驱动未加载：`lsusb`、`ethtool -i can0`；
- `state DOWN` → 按示例三步拉起，注意先 `down` 才能改 bitrate；
- `BUS-OFF` / `ERROR-PASSIVE` → 查终端电阻、CAN_H/CAN_L、比特率；
- 权限不足 → 用 `sudo`，或把当前用户加入有权限的组。

## 所属步骤

[00_环境配置/04_CAN链路](../00_环境配置/04_CAN链路.md)
