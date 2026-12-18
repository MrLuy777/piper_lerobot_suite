# 04 CAN 链路

**目的**：`can0` 以 1 Mbit 进入可用状态，控制器健康，四路数据流有断言过的来源。

## 操作

本仓**不配置 CAN**（只读优先），以下命令由你手工执行：

```bash
sudo ip link set can0 down
sudo ip link set can0 type can bitrate 1000000
sudo ip link set can0 up
ip -details link show can0
```

## 本机事实（2026-12-10 取证）

| 事实 | 值 | 取证命令 |
|---|---|---|
| USB-CAN 适配器 | 1 块，`gs_usb` 驱动 | `lsusb \| grep -i geschwister`；`ethtool -i can0` |
| CAN 接口 | 只有 `can0` 一块 CAN 网卡 | `ip -br link show type can` |
| 比特率 / 链路 | `bitrate 1000000`，`state UP` | `ip -details link show can0` |
| 控制器状态 | `ERROR-ACTIVE` 为健康 | `ip -details link show can0 \| grep 'can state'` |
| 从臂反馈 | `0x2A1–0x2A8`，关节/夹爪 200 Hz † | `timeout --foreground 5 candump -t d can0,2A1:7FF \| wc -l` |
| 电机级信息 | `0x251–0x256`，每电机 100 Hz | `timeout --foreground 5 candump -t d can0,251:7FF \| wc -l` |
| 主臂帧 | 仅 `0x155–0x157/0x159/0x151`；静止不发 | `timeout --foreground 5 candump -t d can0,155:7FF \| wc -l` |
| 主从角色 | `0xFA` 主 / `0xFC` 从，由上位机或 SDK 设置 | `grep -rn 0xFA piper_sdk/piper_msgs` |

† 速率来自 2026-12-09 的数据集统计，本次没有重跑 `candump`。`candump` 只监听，与正式采集并行
会造成丢帧或误判，建议串行执行。

## 验收

| 验收项 | 命令 | 通过判据 |
|---|---|---|
| 链路健康 | `scripts/check/can.sh` | 退出码 0：`state UP` + `bitrate 1000000` + `can state ERROR-ACTIVE` |
| 四路有帧 | `scripts/check/probe.sh`（下一步） | 带动主臂后四路 `stream_hz > 0` |

`check/can.sh` 只执行 `ip` 查询，不会 up/down、不改比特率。

> 单从臂（主臂不在总线）时只有 state 两路，「四路有帧」永远不满足；那种接法的链路判据见
> [03/02 单从臂接入](../03_模型推理/02_单从臂接入.md)。

## 失败时先查什么

- `接口不存在` → USB-CAN 没插好或驱动未加载：`lsusb`、`ethtool -i can0`；
- `BUS-OFF` / `ERROR-PASSIVE` → 终端电阻、CAN_H/CAN_L、比特率；
- `state DOWN` → 按上面的 `ip link set` 三步重新拉起，注意 `down` 后才能改 bitrate；
- 权限不足 → 用 `sudo`，或把当前用户加入有权限的组；
- 有帧但 Hz 为 0 → 主臂静止时正常，先带动主臂和夹爪再测；
- 命令只回「已终止」没有数字 → 少写 `timeout --foreground`，`wc` 被一起终止了；
- `candump ... | wc -l` 输出 `0` 但不确定是否真没帧 → 先跑 `scripts/check/can.sh` 确认接口 `UP`，再去掉 `| wc -l` 直接监听，防止 `candump` 报错退出被 `wc -l` 掩盖成 `0`（若需覆盖全部主臂帧，过滤可写为 `can0,155:7FF,156:7FF,157:7FF,159:7FF,151:7FF`）。

## 对应脚本

- 验收：`scripts/check/can.sh`
- 运行：无（本仓不配置 CAN）
- 用例：无（系统层，不 mock `ip` 输出）
- 参数与退出码：[check-can](../命令参考/check-can.md)
