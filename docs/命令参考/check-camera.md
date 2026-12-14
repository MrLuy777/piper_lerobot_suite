# `piper-suite check camera`（`scripts/check/camera.sh`）

单从臂纯相机独立取图检查：验证外置相机与腕部相机的设备打开、分辨率、`fourcc`、`fps` 协商及连续采帧时间戳偏斜（skew），全程不依赖 CAN 与 PyTorch。

## 用法

```bash
piper-suite check camera [--machine configs/machine.toml] [--samples 5] [--max-skew 0.08]
scripts/check/camera.sh [--external-camera /dev/video0] [--wrist-camera /dev/video2]
```

## 常用选项

| 选项 | 说明 | 默认值 |
|---|---|---|
| `--machine <路径>` | 硬件配置文件 | `configs/machine.toml` |
| `--external-camera <路径>` | 覆盖外置相机设备节点 | 配置值 |
| `--wrist-camera <路径>` | 覆盖腕部相机设备节点 | 配置值 |
| `--width <px>` / `--height <px>` | 覆盖双相机分辨率 | 配置值 |
| `--camera-fps <fps>` | 覆盖双相机帧率 | 配置值 |
| `--samples <N>` | 连续双机同步采帧样本数 | `5` |
| `--max-skew <秒>` | 允许的最大双机帧时间差 | `0.08` |

## 退出码

- `0`：双相机均可正常出图，形状符合配置且时间偏斜未超限
- `1`：相机设备无法打开、出图超时、分辨率不匹配或 skew 超限
