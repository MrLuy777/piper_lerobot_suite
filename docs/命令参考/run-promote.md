# run/promote.sh

数据集归档。脚本：[scripts/run/promote.sh](../../scripts/run/promote.sh)

## 用途

先把数据集从暂存区归档到 `PIPER_DATA_DIR`：调用 `check/dataset.sh` 校验，通过后移动到
`<PIPER_DATA_DIR>/<task>/<暂存目录名>`。归档名与暂存目录名一致，两边一一对应。
校验失败不移动任何文件，目标已存在则拒绝。

## 用法

```bash
scripts/run/promote.sh captures/20261210_2030_pickcube
scripts/run/promote.sh captures/20261210_2030_pickcube --expect-episodes 3
scripts/run/promote.sh captures/20261210_2030_pickcube --dry-run
```

## 选项

| 选项 | 说明 |
|---|---|
| `<数据集根>` | 必填；`run/record.sh` 结束时打印的 root |
| `--expect-episodes <N>` | 传给校验器，集数不符即拒绝归档 |
| `--task <名称>` | 覆盖从 `meta/piper_collection.json` 读到的任务名（归档目录的上一层） |
| `--name <名称>` | 覆盖归档名，默认沿用整个暂存目录名 |
| `--dry-run` | 只校验并打印目标路径，不移动 |
| `-h, --help` | 显示帮助并退出 |

## 命名推断

任务名**不**从目录名推断：暂存目录名是 `<YYYYMMDD>_<HHMM>_<task>_<layout_id>`，
布局后缀让目录名切不出任务名。归档时读数据集自述的 `meta/piper_collection.json`
（采集器写的 `task` / `layout_id`）；归档名默认**整个暂存目录名**：

```
captures/20261211_1751_PickCubeFromCenter_Green
  → <PIPER_DATA_DIR>/PickCubeFromCenter/20261211_1751_PickCubeFromCenter_Green
```

`meta` 缺失或没有 `task` 时报错，用 `--task` 显式指定。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 校验通过并归档（或 dry-run 通过） |
| 1 | 参数/路径/目录已存在等前置问题 |
| 2 | 校验未通过，未移动任何文件 |

## 示例

```bash
scripts/run/promote.sh captures/20261210_2030_pickcube --expect-episodes 3
```

## 失败处理

- `无法从目录名推断` → 用 `--task` / `--name` 显式指定；
- `归档目标已存在` → 说明同一目录名已归档过，确认后换 `--name`，不要覆盖已有数据；
- `该目录已经在 PIPER_DATA_DIR 下` → 已归档过，不要重复归档；
- 校验失败（退出码 2）→ 先按 [check-dataset](check-dataset.md) 修，不要绕过校验。

## 所属步骤

[01_数据采集/04_校验与归档](../01_数据采集/04_校验与归档.md)
