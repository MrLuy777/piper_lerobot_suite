# `piper-suite data merge`（`scripts/run/merge.sh`）

原子合并多个标准 3 路数据集，重建 `meta/piper_episodes.jsonl`、`meta/piper_collection.json`、`meta/merge_info.json` 与 `meta/piper_quality.json`。

## 用法

```bash
piper-suite data merge --out <输出根> [--repo-id <id>] [--plan] <源1> <源2> [...]
scripts/run/merge.sh --out <输出根> [--plan] <源1> <源2> [...]
```

- 合并前强制校验所有源数据集且核对 `fps`、`robot_type`、`codebase_version`、`features` 一致性；
- 先写入同级隐藏临时目录，进程内直调 `validate_dataset` 通过后再原子重命名到目标目录；
- 加 `--plan` 仅校验并打印合并计划。

## 退出码

- `0`：成功
- `3`：源不足、不兼容、校验不通过或输出路径冲突
- `1`：合并或落盘过程异常
