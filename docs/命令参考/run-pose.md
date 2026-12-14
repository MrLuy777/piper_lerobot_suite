# `piper-suite pose`（`scripts/run/pose.sh`）

机械臂只读位姿查看、低速单次下发复位、失能手扶与安全重使能保持。

## 用法

```bash
piper-suite pose show    [--machine configs/machine.toml] [--can can0] [--target j1..g | --from-dataset <根>] [--tol 15.0]
piper-suite pose goto    (--target j1..g | --from-dataset <根>) [--episodes 0,1] [--speed 10] [--dry-run] [--yes]
piper-suite pose release [--can can0] [--yes]
piper-suite pose hold    [--can can0] [--speed 10] [--yes]
```

## 退出码

- `0`：成功（`show` 带目标时在容差内）
- `1`：`show` 超出容差、用户取消或到位/使能超时
- `3`：目标超出机械限位或数据集无法读取首帧
- `130`：`goto` 途中 `Ctrl-C` 中断（立即以当前实测位姿保持）
