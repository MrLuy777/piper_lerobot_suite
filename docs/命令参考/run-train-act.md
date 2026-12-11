# run/train_act.sh

正式训练入口。脚本：[scripts/run/train_act.sh](../../scripts/run/train_act.sh)

## 用途

读 [`configs/train/act.yaml`](../../configs/train/act.yaml)，按其中的 `_run` 段切分数据集、
生成净化后的 lerobot 配置，调用 `lerobot-train`，结束时写 `train_manifest.json`。

命令行**不接受**任何训练参数——数据集、任务名、输出父目录、步数、批大小、验证集索引
只有 `act.yaml` 一个来源。理由和采集侧一致：参数分散到命令行历史里，事后无法追。

## 用法

```bash
scripts/run/train_act.sh --plan      # 只打印解析结果：数据集、集数、切分、步数、输出目录
scripts/run/train_act.sh             # 切分 → 校验 → 训练 → 写 manifest
```

## 选项

| 选项 | 说明 |
|---|---|
| `--plan` | 只打印解析结果，不切分、不训练、不创建目录 |
| `-h, --help` | 显示帮助并退出 |

## 配置项（`configs/train/act.yaml` 的 `_run`）

| 键 | 必填 | 约束 | 说明 |
|---|---|---|---|
| `dataset_root` | 是 | 绝对路径，含 `meta/info.json` | 归档后的数据集根 |
| `task_name` | 是 | `[A-Za-z0-9_.-]+` | 输出目录后缀，建议带批次标识 |
| `output_parent` | 是 | 绝对路径 | 输出**父**目录 |
| `steps` | 否 | 正整数 | 留空按「训练集数 × 300」推导 |
| `batch_size` | 否 | 正整数，默认 8 | 显存不够改这里 |
| `val_episodes` | 否 | 整数列表 | 0-based episode 索引；`[]` 表示不切分 |

`_run` 之外的字段是 lerobot 的 `TrainPipelineConfig`，字段名与上游一致。

## 产物

```
<output_parent>/<YYYYMMDD_HHMM>_<task_name>/
├── resolved_config.yaml     # 剥掉 _run 后交给 lerobot 的最终配置
├── train_manifest.json      # 这次训练的身份证
├── dataset_check.log        # 数据集校验输出
├── train.log                # 训练全过程 stdout/stderr（上游本身不写日志文件）
├── train_out/               # 交给 lerobot 的目录：checkpoints、训练状态
└── split/
    ├── train/               # 仅在 val_episodes 非空时生成
    └── val/
```

同一分钟内重跑会追加 `_2`、`_3`，**绝不复用**已有目录（上游 `validate()` 遇到已存在会直接报错）。

`split/*` 是源数据集的副本，源数据集只读。切分时会带上本仓注解：`piper_episodes.jsonl`
按子集重排并追加 `source_episode_index`，`piper_collection.json` 原样拷贝，另写 `split_info.json`
记录源根与索引映射。

## 执行顺序

1. 读 `_run` 并校验；从 `meta/info.json` 取集数、帧数、schema 版本
2. 算输出目录（复用则加序号）
3. `val_episodes` 非空 → 调 `scripts/lib/split_dataset.py` 切出 train/val
4. 生成 `resolved_config.yaml`：`_run` 剥离，注入 `dataset.root`、`output_dir`、`steps`、
   `batch_size`、`policy.repo_id`
5. **闸门**：`scripts/check/dataset.sh <训练根>`，不通过立即退出，不写任何训练产物
6. `ACCELERATE_MIXED_PRECISION=bf16 python scripts/lib/train_entry.py --config_path=<resolved_config.yaml>`
   （垫片透传给 `lerobot-train`，唯一差别是指标行打印精确步数）；
   配置里的 `output_dir` 指向 `<输出目录>/train_out`——上游 `validate()` 要求该目录不存在，
   而本脚本的产物（配置、日志、manifest）要留在输出目录里，所以分层；
   同时把输出 tee 到 `train.log`，退出码取 `PIPESTATUS[0]`，不被 tee 覆盖。
   走垫片是因为上游 `format_big_number(precision=0)` 会把 1200/1600/2000/2400 都压成 `1K`/`2K`，
   日志无法与 checkpoint 目录对账；垫片只替换 `lerobot.utils.logging_utils` 里的这一个函数
7. 写 `train_manifest.json`（训练失败也写，`exit_code` 记真实值，并指向 `train.log`）

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 训练完成 |
| 1 | 参数/配置/数据结构问题（启动前拒绝），或 `--plan` 正常结束 |
| 其它 | `lerobot-train` 的原始退出码，原样透传 |

## 失败处理

- `不是 LeRobot 数据集根` → `dataset_root` 指错，用 `check/dataset.sh` 确认过的归档根；
- `val 索引越界` → 索引是 0-based，范围 `0..集数-1`；合并多组数据后索引会全局重排，需按新数据集重选；
- `数据集校验未通过` → 见输出目录里的 `dataset_check.log`，先修数据，不要绕过闸门；
- 训练中途 OOM → 改 `_run.batch_size`，不要改命令行；
- 末尾报 `401` / `create_repo` → `policy.push_to_hub` 被打开，本仓固定 `false`，不要改；
- `manifest 写入失败` → 权重已产出，只影响可追溯性，检查输出目录权限。

## 所属步骤

[02_模型训练/02_正式训练](../02_模型训练/02_正式训练.md)
