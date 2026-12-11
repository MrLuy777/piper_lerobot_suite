# run/promote.sh

数据集归档。脚本：[scripts/run/promote.sh](../../scripts/run/promote.sh)

## 用途

先把数据集从暂存区归档到 `PIPER_DATA_DIR`：调用 `check/dataset.sh` 校验，通过后移动到
`<PIPER_DATA_DIR>/<task>/<YYYYMMDD>_s<N>`。校验失败不移动任何文件，目标已存在则拒绝。

## 用法

```bash
scripts/run/promote.sh captures/20261210_2030_pickcube_s1
scripts/run/promote.sh captures/20261210_2030_pickcube_s1 --expect-episodes 3
scripts/run/promote.sh captures/20261210_2030_pickcube_s1 --dry-run
```

## 选项

| 选项 | 说明 |
|---|---|
| `<数据集根>` | 必填；`run/record.sh` 结束时打印的 root |
| `--expect-episodes <N>` | 传给校验器，集数不符即拒绝归档 |
| `--task <名称>` | 覆盖从目录名推断的任务名 |
| `--date <YYYYMMDD>` | 覆盖从目录名推断的日期 |
| `--name <sN>` | 覆盖归档名（默认沿用 `s<N>`） |
| `--dry-run` | 只校验并打印目标路径，不移动 |
| `-h, --help` | 显示帮助并退出 |

## 命名推断

目录名必须形如 `<YYYYMMDD>_<HHMM>_<task>_s<N>`；缺 `--task` / `--date` / `--name` 时从中推断，
推断失败则报错。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 校验通过并归档（或 dry-run 通过） |
| 1 | 参数/路径/目录已存在等前置问题 |
| 2 | 校验未通过，未移动任何文件 |

## 示例

```bash
scripts/run/promote.sh captures/20261210_2030_pickcube_s1 --expect-episodes 3
```

## 失败处理

- `无法从目录名推断` → 用 `--task` / `--date` / `--name` 显式指定；
- `归档目标已存在` → 换 `--name s<N+1>`，不要覆盖已有数据；
- `该目录已经在 PIPER_DATA_DIR 下` → 已归档过，不要重复归档；
- 校验失败（退出码 2）→ 先按 [check-dataset](check-dataset.md) 修，不要绕过校验。

## 所属步骤

[01_数据采集/04_校验与归档](../01_数据采集/04_校验与归档.md)
