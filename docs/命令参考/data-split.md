# `piper-suite data split`

按 episode 索引、采集批次 `layout_id` 或目标区域 `goal_region` 计算离线训练集与留出集（holdout），用于严禁分布泄露的训练与离线评估。

## 用法

```bash
piper-suite data split <数据集根> [--holdout-episodes 0,1] [--holdout-layout-ids layout-B] [--holdout-goal-regions right]
```

## 常用选项

| 选项 | 说明 | 默认值 |
|---|---|---|
| `<数据集根>` | 标准 3 路数据集目录（需含 `meta/piper_episodes.jsonl`） | 必填 |
| `--holdout-episodes <列表>` | 逗号分隔的留出 episode 索引 | 空 |
| `--holdout-layout-ids <列表>` | 逗号分隔的留出布局标签（须能在数据集中匹配） | 空 |
| `--holdout-goal-regions <列表>` | 逗号分隔的留出目标区域（`left` / `center` / `right`） | 空 |

- 仅做确定性集合切分并输出 JSON（含 `total_episodes`、`train_episodes`、`holdout_episodes`、`holdout_by_rule`），不修改数据集文件；
- 若指定标签未匹配任何 episode 或留出后训练集为空，则判定校验失败。

## 退出码

- `0`：切分成功并打印 JSON
- `3`：数据集注解缺失、标签未匹配或训练集/留出集为空
