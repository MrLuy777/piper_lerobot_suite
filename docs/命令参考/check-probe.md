# `piper-suite check probe`（`scripts/check/probe.sh`）

主从只读 CAN + 双相机同步探针，验证四路 CAN 与双相机帧率、时间偏斜和形状。

## 用法

```bash
piper-suite check probe [--machine configs/machine.toml] [--can can0] [--duration 5.0] [--fps 10]
scripts/check/probe.sh [--duration 5.0]
```

## 退出码

- `0`：至少采集到 1 帧全部有效的同步快照
- `3`：全程无有效同步快照（如主臂未动导致 0 Hz、反馈过期或相机偏斜超限）
- `1`：硬件或设备打开失败
