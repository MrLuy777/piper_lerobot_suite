# `piper-suite check config`（`scripts/check/config.sh`）

校验本机硬件 Profile（`configs/machine.toml`）字段完整性、相机独立参数与设备节点存在性。

## 用法

```bash
piper-suite check config [--machine configs/machine.toml] [--allow-missing]
scripts/check/config.sh [--machine configs/machine.toml] [--allow-missing]
```

## 退出码

- `0`：校验通过
- `2`：文件不存在或 TOML 语法错误
- `3`：字段缺失、类型错误、相机路径重复或设备节点不存在（未加 `--allow-missing`）
