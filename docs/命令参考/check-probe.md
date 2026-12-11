# check/probe.sh

冒烟检查。脚本：[scripts/check/probe.sh](../../scripts/check/probe.sh)

## 用途

先跑离线契约用例，再调用 `piper-collect probe` 只读探测：follower/leader 的关节与夹爪四路
CAN 流、external/wrist 两路相机，以及时间戳是否足够新。不使能、不改 CAN、不写数据集。

## 用法

```bash
scripts/check/probe.sh
scripts/check/probe.sh --duration 5 --preview
scripts/check/probe.sh --offline
```

## 选项

| 选项 | 说明 |
|---|---|
| `--can <名称>` | CAN 接口，默认 `PIPER_CAN` |
| `--duration <秒>` | probe 时长，默认 3 |
| `--preview` | 打开预览窗口（external 左、wrist 右） |
| `--offline` | 只跑离线用例，不接触真机 |
| `-h, --help` | 显示帮助并退出 |

相机路径与取图参数来自 `configs/cameras.toml`，采样率来自 `PIPER_FPS`。

## 操作

启动后先按回车，然后在 probe 的几秒内小幅带动主臂和夹爪——主臂静止时不发控制帧。

## 验收

| 项 | 判据 |
|---|---|
| `valid` | `true` |
| `stream_hz` | 四路都 > 0（从臂约 200 Hz；主臂只在被带动时出现） |
| `camera_shapes` | 两路都是 `[480, 640, 3]` |
| `stream_age_s` | 从臂两路 ≤ 0.2 s |

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 至少一个有效快照 |
| 2 | probe 跑完但没有有效快照 |
| 1 | 参数/配置/依赖问题（启动前拒绝） |

## 失败处理

- `valid: false` + 0 Hz → 带动主臂和夹爪再跑；
- `missing stream` / `stale stream` → 主从角色、上电顺序、CAN 线；
- 相机打不开 → `fuser -v <节点>` 查占用，先关预览窗口和上一次 record；
- 退出码 2 → 按 JSON 的 `error` 字段排查。

## 所属步骤

[01_数据采集/01_冒烟](../01_数据采集/01_冒烟.md)
