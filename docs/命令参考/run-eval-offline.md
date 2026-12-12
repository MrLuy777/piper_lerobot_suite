# run/eval_offline.sh

离线评估入口。脚本：[scripts/run/eval_offline.sh](../../scripts/run/eval_offline.sh)

## 用途

读 `--config` 指定的评估配置，在留出集上评估一个或多个 checkpoint，写
`offline_metrics.json`。评估在训练之外跑，不改训练循环；同一份 checkpoint 可以换
episode、换数据集重跑。

## 配置来源

[`configs/eval/act_example.yaml`](../../configs/eval/act_example.yaml) 是入库模板；
真实配置复制到 `configs/eval/` 下并改，例如：

```bash
cp configs/eval/act_example.yaml configs/eval/act.local.yaml
```

与训练配置**同名配对**：`configs/train/X.yaml` ↔ `configs/eval/X.yaml`。训练配置的
`_run.mode` 为 `train+eval` 时，`train_act.sh` 训练成功后自动调用同名这一份。

## 用法

```bash
scripts/run/eval_offline.sh --config configs/eval/act.local.yaml --plan   # 只解析，不加载模型
scripts/run/eval_offline.sh --config configs/eval/act.local.yaml          # 评估并写指标
scripts/run/eval_offline.sh --config configs/eval/act.local.yaml --allow-train --device cpu
```

## 选项

| 选项 | 说明 |
|---|---|
| `--config <yaml>` | 必填；评估配置，相对路径按仓库根解析，不能指向模板本身 |
| `--run <目录>` | 覆盖配置里的 `run`；`train+eval` 时由训练脚本注入新目录 |
| `--allow-train` | 允许评估集与训练集重叠；产物记 `leakage: true` |
| `--device <设备>` | 覆盖 checkpoint 里的 device；没卡时会自动退到 `cpu` |
| `--batch-size <N>` | 一个前向的样本数，默认 16 |
| `--passes <N>` | `vae_recon` 前向次数取均值，默认 3（VAE 采样有噪声） |
| `--plan` | 只打印解析结果，不加载模型、不创建目录 |
| `-h, --help` | 显示帮助并退出 |

命令行**不接受** `episodes` 覆盖：评估口径只能来自配置，避免散落到命令行历史。

## 配置项

| 键 | 必填 | 约束 | 说明 |
|---|---|---|---|
| `mode` | 是 | 必须是 `eval` | 类型守卫：防训练配置误传 |
| `run` | 是 | 绝对路径，含 `train_out/checkpoints` | 训练产物目录；`train+eval` 时可被 `--run` 覆盖 |
| `checkpoint` | 是 | `latest` / `all` / 步数 / 绝对路径 | `latest` 走 `last` 软链并解成真实目录 |
| `dataset_root` | 是 | 绝对路径，含 `meta/info.json` | 评估数据集；跨布局时换另一批 |
| `episodes` | 是 | 非空整数列表 | 0-based，必须落在 `total_episodes` 内 |
| `allow_train_episodes` | 否 | 布尔，默认 `false` | 与 `--allow-train` 等价 |
| `output_parent` | 是 | 绝对路径 | 产物父目录 |

## 产物

```
<output_parent>/<YYYYMMDD_HHMM>_eval_<run 目录名>/
└── offline_metrics.json
```

`results[]` 每项对应一个 checkpoint：

| 字段 | 含义 |
|---|---|
| `prediction.l1_eval` | **主指标**：`z=0`、eval 模式下的 chunk L1（归一化空间、按 `action_is_pad` 掩码） |
| `prediction.mae` / `hold_mae` | 执行窗口（前 `n_action_steps` 步）逐关节误差，单位 rad / m |
| `prediction.hold_ratio` | 逐关节 `mae / hold_mae` 再平均；`hold` = 把当前 `state` 复制成整段动作 |
| `prediction.mae_by_horizon` | 执行窗口内第 0..`n_action_steps-1` 步的误差，看它是否随步数增长 |
| `vae_recon` | **训练目标**：`l1 + kl_weight × kl`。VAE 的 `z` 取自后验（用到了真值 action），是自编码误差，只用来和 `train.log` 对账，**不能当预测能力** |
| `probes.norm_roundtrip_max` | 真值走一遍 normalize→unnormalize 的最大偏差，应当 ~1e-7；不为 0 说明归一化接错 |
| `manifest` | `checked` / `overlap` / `leakage` / `root_matches` |

## 执行顺序

1. 读配置并校验（`mode` / 路径 / episodes 范围）
2. 解析 `run` 与 `checkpoint`（`latest` 解析软链、`all` 展开全部 step）
3. 读 `<run>/train_manifest.json`，比对 `train_episodes`：有交集即报错（除非放行）
4. 逐 checkpoint：加载 policy 与 **checkpoint 自带的** processor，构建带 `delta_timestamps`
   的数据集，只在 `frame_index % n_action_steps == 0` 的重规划点上取样本
5. 前向 → 反归一化 → 指标 → 写 `offline_metrics.json`

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 评估完成（`--plan` 也返回 0） |
| 1 | 运行期失败（加载模型、读数据、前向出错） |
| 2 | 用法错误（缺 `--config`、模板当配置等） |
| 3 | 配置或校验不合法（`mode` 不对、episodes 越界、train/holdout 重叠） |

## 失败处理

- `mode 必须是 eval` → 传成了训练配置；训练配置在 `configs/train/`；
- `评估集与训练集重叠` → 这些集模型训练时见过，不能当泛化结果；确认要评训练集请加 `--allow-train`；
- `找不到 train_manifest.json` → 只警告、继续；冲突校验记为 `checked: false`；
- `checkpoint 里存的 device 是 cuda 但没卡` → 自动退 `cpu`；也可显式 `--device cpu`；
- `norm_roundtrip_max` 不为 0 → 归一化统计量与数据不匹配，先查 processor 是否来自 checkpoint；
- `没有有效的执行窗口样本` → 评估集太短或 `action_is_pad` 全为真，换 episode。

## 所属步骤

[02_模型训练/03_离线评估](../../docs/02_模型训练/03_离线评估.md)
