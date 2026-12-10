# 硬件与 CAN

> 本文是一台特定机器上的参考实现，不是规范。你的 CAN 名、相机节点、主从接法都可能不同。
> 每条事实附取证命令，请在自己机器上重跑并更新本表。

本机是 AgileX Piper 主从臂 + 单块 USB-CAN 适配器 + 两路 USB 相机的工作站。下表的值只对这台机器
成立。“取证日期”是最近一次确认该值的时间；标 † 的速率来自 2026-12-09 的数据集统计，本次没有重跑
`candump`。取证命令里的 `piper_sdk/...` 指上游检出根（本机在 `data/piper/piper_sdk/`）。

## 事实表

| 事实 | 值 | 取证命令 | 取证日期 |
|---|---|---|---|
| USB-CAN 适配器 | 1 块，`gs_usb` 驱动 | `lsusb \| grep -i geschwister`；`ethtool -i can0` | 2026-12-10 |
| CAN 接口 | 只有 `can0` 一块 CAN 网卡 | `ip -br link show type can` | 2026-12-10 |
| 比特率 / 链路 | `bitrate 1000000`，`state UP` | `ip -details link show can0` | 2026-12-10 |
| 控制器状态 | `ERROR-ACTIVE` 为健康 | `ip -details link show can0 \| grep 'can state'` | 2026-12-10 |
| 从臂反馈 | `0x2A1–0x2A8`，关节/夹爪 200 Hz † | `timeout 5 candump -t d can0,2A1:7FF \| wc -l` | 2026-12-09 |
| 电机级信息 | `0x251–0x256`，每电机 100 Hz | `timeout 5 candump -t d can0,251:7FF \| wc -l` | 2026-12-09 |
| 主臂帧 | 仅 `0x155–0x157/0x159/0x151`；静止不发 | `timeout 5 candump -t d can0,155:7FF \| wc -l` | 2026-12-09 |
| 主从角色 | `0xFA` 主 / `0xFC` 从，由上位机或 SDK 设置 | `grep -rn 0xFA piper_sdk/piper_msgs` | 2026-12-10 |
| 上电顺序 | 先从臂，再主臂，等待数秒 | 上游 `double_piper.MD` §1 第 3 条 | 2026-12-10 |
| 双臂接线 | 主臂、从臂接同一块 CAN 模块、同一总线 | 上游 `double_piper.MD` §1 第 2 条 | 2026-12-10 |
| 外部相机 | UGREEN Camera 2K，`video6` | `v4l2-ctl --list-devices` | 2026-12-10 |
| 腕部相机 | RealSense 435i 彩色，`video4` | `v4l2-ctl -d /dev/video4 --list-formats-ext` | 2026-12-10 |
| metadata 节点 | `video1/3/5/7` 不提供图像格式 | 对每个节点跑 `--list-formats-ext` | 2026-12-10 |

说明：角色值 `0xFA/0xFC` 是厂商协议里的 `linkage_config`，不是本仓发明的约定。采集器只读，
`ConnectPort(piper_init=False)`，不会改角色、不会使能、不会切模式。

注意：本机 `/dev/v4l/by-id/` 当前为空（相机未插或未上电时也会为空），不能假设示例里的 by-id
路径一定存在。写文档后复查时 `/dev/video*` 也已为空；若同样看不到节点，先接好相机/上电，再
`ls -l /dev/v4l/by-id/`。上表的 `video4/video6` 是 2026-12-10 枚举到的值，接回相机后请重查。

## 重新取证

以下命令只读，不发送控制帧。执行前确认没有采集或遥操作进程占用总线。

### CAN 链路

```bash
ip -br link show type can
ip -details link show can0
ip -s link show can0          # errors 应为 0
```

判据：`state UP`、`bitrate 1000000`、`can state ERROR-ACTIVE`。若出现 `BUS-OFF` 或
`ERROR-PASSIVE`，先查终端电阻、CAN_H/CAN_L 和波特率，再恢复采集。

### 帧率

```bash
# 5 秒计数，除以 5 得到 Hz
timeout 5 candump -t d can0,2A1:7FF | wc -l
timeout 5 candump -t d can0,251:7FF | wc -l

# 主臂静止时计数应接近 0；用手带动主臂后应出现帧
timeout 5 candump -t d can0,155:7FF | wc -l
```

`candump` 只做监听；与正式采集并行会带来丢帧或误判，建议串行执行。

### 相机

```bash
v4l2-ctl --list-devices
for d in /sys/class/video4linux/video*; do
  printf '%s: ' "${d##*/}"; cat "$d/name"
done
v4l2-ctl -d /dev/video4 --list-formats-ext
v4l2-ctl -d /dev/video6 --list-formats-ext
```

判据：`video4` 与 `video6` 能列出 640×480 的 YUYV/MJPG；`video1/3/5/7` 不列格式。节点号会在
重插后漂移，正式配置优先用 `/dev/v4l/by-id/...`，并在每次采集前重查。

## 这台机器上不支持的事

**单总线上的软件遥操作。** 主臂已经在周期发送 `0x155/0x156/0x157`；如果 PC 再向同一条总线写
同一组 ID，同一 ID 会出现两个发送源，从臂会先后收到两个目标，最终行为不可预期。本机没有
第二块 CAN 适配器，也没有第二路总线，所以仓库不提供软件遥操作脚本。

要做软件遥操作，至少需要：

1. 第二块 USB-CAN 适配器，建立独立的 `can1`；
2. 主臂一块、从臂另一块，PC 只在从臂总线上写控制帧；
3. 重新验证主从角色、上电顺序、急停和工作空间。

这是待验证项，不是本仓已实现的功能。
