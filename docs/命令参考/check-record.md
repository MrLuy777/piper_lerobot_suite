# `scripts/check/record.sh`

采集前纯运行时联合验收：依次执行 `piper-suite check config`、`check can` 与 `check camera`（不运行 `pytest`）。

## 用法

```bash
scripts/check/record.sh [--machine configs/machine.toml]
```

## 退出码

- `0`：配置、CAN 与双相机全部通过
- 非 `0`：透传对应子命令失败码
