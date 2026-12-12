# run/merge.sh

数据集合并。脚本：[scripts/run/merge.sh](../../scripts/run/merge.sh)

## 用途

把多个**已归档**的 LeRobot 数据集 root 按命令行顺序拼成一个训练集，并重建本仓自己的两份注解：

- `meta/piper_episodes.jsonl`：`episode_index` 按源顺序重排成连续区间，保留每集的
  `goal_region` / `layout_id` / `task` / `success`，追加 `source_root` 与 `source_episode_index`；
- `meta/piper_collection.json`：`task` / `layout_id` 全源一致就保留，否则写 `mixed`，
  `goal_sequence` 按合并顺序拼接，另加 `merged` / `source_roots`；
- `meta/merge_info.json`：记录每个源的路径、集数/帧数、`episode_index` 偏移、lerobot 版本与时间。

为什么不用 `lerobot-edit-dataset --operation.type merge`：上游只搬 LeRobot 标准元数据，
上面两份 `piper_*` 文件不会进结果；`piper-check` 又只在注解文件存在时校验条数，合并后会
「无标注但校验通过」。所以本脚本调用上游 `aggregate_datasets` 搬数据，自己重建注解。

## 用法

```bash
scripts/run/merge.sh --out "$PIPER_DATA_DIR/PickCubeFromCenter" \
  "$PIPER_DATA_DIR/PickCubeFromCenter/20261211_1751_PickCubeFromCenter_Green" \
  "$PIPER_DATA_DIR/PickCubeFromCenter/20261211_1843_PickCubeFromCenter_Yellow"

# 只看校验结果与目标路径，不写任何文件
scripts/run/merge.sh --out "$PIPER_DATA_DIR/PickCubeFromCenter" --plan <源根> <源根>
```

## 选项

| 选项 | 说明 |
|---|---|
| `--out <目录>` | 必填；合并结果的父目录，必须已存在，结果落在 `<目录>/<名称>` |
| `--name <名称>` | 输出目录名，默认 `<YYYYMMDD_HHMM>_merged`；只允许 `[A-Za-z0-9_.-]` |
| `--plan` | 只做前置校验并打印计划，不创建目录、不合并、不跑复验 |
| `-h, --help` | 显示帮助并退出 |

源根至少两个，按给定顺序拼接；相对路径按**仓库根**解析。重名不覆盖：自动追加 `_2`、`_3`。

## 合并规则

- **硬约束**：`fps`、`robot_type`、`features`、`codebase_version` 必须完全一致；本仓还会比对
  `piper_collection.json` 的 `state` / `action` 维度与单位。不一致直接拒绝并指出是哪一份、哪个字段。
- **索引**：源 i 的 episode `k` → 合并后 `offset_i + k`，`offset_i` 是前 i 个源的集数之和。
  例：Green 0–7 + Yellow 0–7 → 合并后 0–15，Yellow 的 episode 7 变成 15。
- **源只读**：输出不能等于源根、不能落在源根里，源根也不能落在输出里。
- **原子落盘**：先写同级隐藏目录 `.<名称>.partial-<pid>`，集数/帧数/列/注解数全部校验通过后
  才改名为目标目录；失败自动删除 partial。
- **不并发**：输出旁会短暂出现 `<目标>.lock`，同名合并同时只允许一个。

## 产物

```
<out>/<名称>/
├── data/  videos/（或 images/）      # 上游按源顺序搬过来的数据
└── meta/
    ├── info.json                    # total_episodes/frames = 各源之和，split=train:0:N
    ├── episodes/  tasks.parquet  stats.json
    ├── piper_episodes.jsonl         # 重建：N 行，index 0..N-1
    ├── piper_collection.json        # 合并版自述（task/layout 可能为 mixed）
    └── merge_info.json              # 来源与索引映射，训练溯源用
```

## 执行顺序

1. 校验参数、源根、输出父目录、同名锁；
2. `merge_dataset.py`：逐源读 `info.json` / `piper_collection.json` / `piper_episodes.jsonl`，
   比对 schema 与 `state`/`action` 定义，检查标注条数与索引连续；
3. 检查输出路径、剩余空间（按各源体积之和估算）；
4. `aggregate_datasets` 写到 partial；
5. 重建 `piper_episodes.jsonl` / `piper_collection.json` / `merge_info.json`；
6. 对 partial 跑 `piper-check`（集数、帧数、列、NaN、CAN 频率、注解条数），通过后改名；
7. 对目标再跑 `scripts/check/dataset.sh --expect-episodes N`（完整契约用例 + `piper-check`）。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 合并完成且复验通过（或 `--plan` 通过） |
| 1 | 参数/路径/锁等前置问题，或上游合并/落盘失败 |
| 2 | 合并完成但复验（`check/dataset.sh`）未通过；**目标目录保留**，先查再训练 |
| 3 | 源数据不满足合并条件（schema/features 不一致、注解缺失或索引不连续等），未写任何数据 |

## 示例

```bash
# 1) 先看计划：几集、几帧、哪两份不兼容
scripts/run/merge.sh --out "$PIPER_DATA_DIR/PickCubeFromCenter" --plan \
  "$PIPER_DATA_DIR/PickCubeFromCenter/20261211_1751_PickCubeFromCenter_Green" \
  "$PIPER_DATA_DIR/PickCubeFromCenter/20261211_1843_PickCubeFromCenter_Yellow"

# 2) 确认后合并
scripts/run/merge.sh --out "$PIPER_DATA_DIR/PickCubeFromCenter" \
  --name PickCube_GreenYellow \
  "$PIPER_DATA_DIR/PickCubeFromCenter/20261211_1751_PickCubeFromCenter_Green" \
  "$PIPER_DATA_DIR/PickCubeFromCenter/20261211_1843_PickCubeFromCenter_Yellow"
```

## 失败处理

- `features 不一致` / `fps 不一致` → 两次采集的相机分辨率、schema 或采样率不同，不能直接拼；
  重采或先做显式 schema 转换，不要改 `info.json` 绕过；
- `缺少 piper_episodes.jsonl` 或 `episode_index 与 info.json 不一致` → 源数据不是本仓完整采集产物，
  或删过 episode；先修源数据，别手工补注解来骗过校验；
- `输出已存在` → 换 `--name`（脚本对 wrapper 重名会自动加序号；直接调 Python 不会）；
- `同名合并正在进行` → 确认没有遗留进程后删掉 `<目标>.lock`；崩溃留下的
  `.<名称>.partial-*` 也可删；
- 复验退出码 2 → 数据集保留在目标目录，按 [check-dataset](check-dataset.md) 的 `issues` 查，
  不要拿去训练；
- **训练前必须重选 `val_episodes`**：合并后索引全局重排，原 `act.yaml` 里的索引指向的可能是另一批数据。

## 所属步骤

[01_数据采集/04_校验与归档](../01_数据采集/04_校验与归档.md)（归档后、正式训练前的可选步骤）
