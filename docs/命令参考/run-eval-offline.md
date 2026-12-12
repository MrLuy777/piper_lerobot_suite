# run/eval_offline.sh

离线评估入口。脚本：[scripts/run/eval_offline.sh](../../scripts/run/eval_offline.sh)

## 用途

在留出集上算推理 loss：`z=0` 的 chunk L1，归一化空间，按 `action_is_pad` 掩码，
对有效元素取平均（分母含 action 维度）。评估在训练之外跑，换 checkpoint、换 episode 都不用改代码。

## 用法

```bash
scripts/run/eval_offline.sh --config configs/eval/act.local.yaml --plan
scripts/run/eval_offline.sh --config configs/eval/act.local.yaml
```

与 `configs/train/X.yaml` 同名配对；训练配置 `mode: train+eval` 时训练成功后自动调用。

## 选项

| 选项 | 说明 |
|---|---|
| `--config <yaml>` | 必填；相对路径按仓库根解析 |
| `--run <目录>` | 覆盖配置里的 `run`（`train+eval` 时由训练脚本注入） |
| `--allow-train` | 允许评估集与训练集重叠，产物记 `leakage: true` |
| `--device <设备>` | 覆盖 checkpoint 里的 device；没卡时自动退 `cpu` |
| `--batch-size <N>` | 默认 16 |
| `--plan` | 只打印解析结果，不加载模型 |

## 配置项

| 键 | 必填 | 说明 |
|---|---|---|
| `mode` | 是 | 必须 `eval`，防训练配置误传 |
| `run` | 是 | 训练产物目录（含 `train_out/checkpoints`） |
| `checkpoint` | 是 | `latest` / `all` / 步数 / 绝对路径 / 列表（如 `[4000, 12000]`） |
| `dataset_root` | 是 | 评估数据集根 |
| `episodes` | 是 | 非空整数列表，0-based |
| `train_episodes` | 否 | 附加组：`[]` 关闭 / `rest` 全集−episodes / 整数列表 |
| `allow_train_episodes` | 否 | 同 `--allow-train` |
| `output_parent` | 是 | 产物父目录 |

## 产物

```
<output_parent>/<YYYYMMDD_HHMM>_eval_<run 名>/offline_metrics.json
```

```json
{
  "model": {"params_m": 51.57, "chunk_size": 50, "n_action_steps": 5, "latent_dim": 32},
  "dataset": {"root": "...", "episodes": [15], "train_episodes": [0, 1, 2]},
  "results": [{
    "checkpoint": {"label": "036000", "step": 36000, "path": "..."},
    "loss": {"mean": 0.4360, "max": 0.4360, "min": 0.4360},
    "loss_train": {"mean": 0.0688, "max": 0.2030, "min": 0.0157}
  }]
}
```

`loss` 是每个 episode 一个 loss 的 mean/max/min；`train_episodes` 为空时没有 `loss_train` 键。

产物里 `schema_version` 当前为 4；schema 3 及更早的 loss 分母漏了 action 维度（放大
`action_dim` 倍），不要与新产物混比。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 完成（`--plan` 也是 0） |
| 1 | 运行期失败（加载模型、读数据、前向出错） |
| 2 | 用法错误 |
| 3 | 配置或校验不合法（mode、episodes 越界、与训练集重叠） |

## 失败处理

- `mode 必须是 eval` → 传成了训练配置；
- `评估集与训练集重叠` → 这些集训练时见过，确认要评请加 `--allow-train`；
- `归一化往返误差` → processor 不是从 checkpoint 加载的；
- 找不到 `train_manifest.json` → 只警告，冲突校验记 `checked: false`；
- `manifest 里没有 train_episodes 列表` → 旧格式 manifest（`train_episodes` 是计数不是列表），
  冲突校验跳过；用新训练产出的 run 才会真正校验。

## 所属步骤

[02_模型训练/03_离线评估](../../docs/02_模型训练/03_离线评估.md)
