# `piper-suite check env`（`scripts/check/env.sh`）

软件环境、依赖隔离与系统工具链自检（只读、无硬件可跑）。

## 用法

```bash
piper-suite check env [--strict-tools]
scripts/check/env.sh [--strict-tools]
```

## 检查项

- Python 3.11、`lerobot==0.4.4`、`piper_suite` 本仓源码位置、`pyyaml`、`piper-sdk`；
- `PYTHONPATH` 隔离状态；
- 系统工具：`ip`、`candump`、`v4l2-ctl`、`ffmpeg`（默认缺失打 `WARN`，加 `--strict-tools` 判失败）。

## 退出码

- `0`：全部通过
- `1`：任一必检项失败
