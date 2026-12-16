# `piper-suite data relabel`（`scripts/run/relabel.sh`）

创建已有标准 3 路数据集的独立副本，在不修改源目录的前提下改写每帧的 LeRobot 自然语言 `task` 字段、重写 `meta/tasks.parquet`，并同步对齐 `meta/piper_collection.json` 与 `meta/piper_episodes.jsonl`（补全 `data_task_name`）。

## 用法

```bash
piper-suite data relabel <源数据集根> --out <副本输出根> --task "<自然语言指令>" [--data-task-name <归档短名>] [--repo-id <id>] [--plan]
scripts/run/relabel.sh <源数据集根> --out <副本输出根> --task "<自然语言指令>" [--data-task-name <归档短名>] [--plan]
```

- 源数据集先经过 `validate_dataset` 校验，且全程只读；
- 副本先写入同级隐藏临时目录，更新 `tasks.parquet`、`data/**/*.parquet`、`meta/episodes/**/*.parquet` 与 Piper 元数据并校验通过后再原子重命名到 `--out`；
- 未传 `--data-task-name` 时，优先沿用源数据集 `meta/piper_collection.json` 的 `data_task_name` 或合规 `task` 短名。

## 退出码

- `0`：成功
- `3`：参数不合法、源校验未通过或输出路径已存在
- `1`：复制或重标过程异常
