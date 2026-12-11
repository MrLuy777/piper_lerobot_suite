# check/dataset.sh

数据集校验。脚本：[scripts/check/dataset.sh](../../scripts/check/dataset.sh)

## 用途

先跑 schema 与校验契约用例，再调用 `piper-check` 检查 episode/frame 数、必需字段、NaN、
CAN 频率、消息/相机年龄、goal 标注数量。只读，不修改数据集。

## 用法

```bash
scripts/check/dataset.sh <数据集根>
scripts/check/dataset.sh <数据集根> --expect-episodes 3
```

## 选项

| 选项 | 说明 |
|---|---|
| `<数据集根>` | 必填；`run/record.sh` 结束时打印的 root；相对路径按仓库根解析 |
| `--expect-episodes <N>` | 要求实际 episode 数严格等于 N |
| `-h, --help` | 显示帮助并退出 |

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 校验通过，无 issues |
| 2 | 校验完成但发现问题（JSON 的 `issues` 非空） |
| 1 | 参数/路径/依赖问题（调用 `piper-check` 前拒绝） |

## 示例

```bash
scripts/check/dataset.sh captures/20261210_1530_pickcube_s1
scripts/check/dataset.sh captures/20261210_1530_pickcube_s1 --expect-episodes 3
```

## 失败处理

- `数据集根不存在` → 用 `ls -1 "$PIPER_CAPTURES_DIR"` 找到实际目录；
- 退出码 2 → 按 JSON `issues` 修复或重采，不要直接用于训练；
- 用例失败 → schema 或校验契约被改坏，先修代码再验数据。

## 所属步骤

[01_数据采集/04_校验与归档](../01_数据采集/04_校验与归档.md)
