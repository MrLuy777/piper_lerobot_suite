# `piper-suite camera check-ref`（`scripts/check/camera_ref_check.sh`）

对比外部相机当前画面与登记的基准，输出每个标签的像素位移、整体平移/旋转/缩放与 OK/WARN/FAIL 分级。流程见 [05_固定相机位姿校准](../01_数据采集/05_固定相机位姿校准.md)。

## 用法

```bash
piper-suite camera check-ref [--frames 10] [--preview]
```

## 常用选项

| 选项 | 说明 | 默认值 |
|---|---|---|
| `--frames <N>` | 检测用帧数（每帧须含 ID 0–3） | `10` |
| `--warn-px` / `--fail-px` | 位移 WARN / FAIL 阈值（像素） | `2.0` / `10.0` |
| `--warn-deg` / `--fail-deg` | 旋转 WARN / FAIL 阈值（度） | `0.3` / `1.0` |
| `--preview` | 实时叠加预览（绿=基准，红=当前，`q`/`Esc` 退出） | 否 |
| `--ref-dir <路径>` | 基准目录 | `configs/camera_reference` |
| `--machine` / `--external-camera` | 硬件配置 / 覆盖相机节点 | 配置值 |

## 退出码

- `0`：OK 或 WARN
- `1`：FAIL（偏移超限或缺标签）、相机读取失败
- `3`：基准不存在，或当前分辨率与基准不一致
