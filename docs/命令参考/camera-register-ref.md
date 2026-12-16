# `piper-suite camera register-ref`（`scripts/check/camera_ref_register.sh`）

登记固定外部相机的基准位姿：连续采帧，要求 ArUco ID 0–3 在**每一帧**都被检测到，取角点中位数写入 `configs/camera_reference/`。流程见 [05_固定相机位姿校准](../01_数据采集/05_固定相机位姿校准.md)。

## 用法

```bash
piper-suite camera register-ref [--frames 30] [--force] [--ref-dir configs/camera_reference]
```

## 常用选项

| 选项 | 说明 | 默认值 |
|---|---|---|
| `--frames <N>` | 参与登记的帧数（另丢弃 5 帧预热） | `30` |
| `--force` | 覆盖已有基准 | 否 |
| `--ref-dir <路径>` | 基准目录（本机配置，不入库） | `configs/camera_reference` |
| `--machine <路径>` | 硬件配置文件 | `configs/machine.toml` |
| `--external-camera <路径>` | 覆盖外置相机设备节点 | 配置值 |

## 退出码

- `0`：基准已写入
- `1`：相机打开或读取失败
- `3`：某 ID 未在每一帧出现（会列出各 ID 出现率与缺失 ID），或基准已存在且未加 `--force`
