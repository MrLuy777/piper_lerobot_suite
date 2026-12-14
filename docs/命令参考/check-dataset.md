# `piper-suite check dataset`（`scripts/check/dataset.sh`）

校验标准 3 路数据集完整性、特征维度、NaN 与强制存在的采集注解。

## 用法

```bash
piper-suite check dataset <root> [--expect-episodes N]
scripts/check/dataset.sh <root> [--expect-episodes N]
```

## 校验内容

- `meta/info.json` 与 `data/**/*.parquet` 存在且 `episode_index` 连续；
- `observation.state` / `action` 为 7 维且无 `NaN`；
- 视频文件与 `meta/info.json` 一致；
- `meta/piper_episodes.jsonl` 与 `meta/piper_collection.json` 必须存在且集数匹配；
- 若存在 `meta/piper_quality.json`，核对状态/帧率质检门槛。

## 退出码

- `0`：无任何问题
- `3`：发现校验问题（`issues` 非空）或集数不符
