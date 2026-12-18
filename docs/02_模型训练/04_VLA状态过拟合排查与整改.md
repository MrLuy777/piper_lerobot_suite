# 04 VLA 状态过拟合排查与整改

**目的**：记录「训练 loss 已收敛但实机推理抓空 / 不看图、不听指令」问题的根因定位、定量判据与整改落地方法（以 `SmolVLA` 为例，诊断方法亦适用于 `ACT` 等策略）。

---

## 1. 已定位的核心问题（以 `20261216_2145_pickcube_smolvla_1216_test01` 为例）

在排除底层执行滞后（已通过跟随调速、夹爪直通与 ACT 时序平滑在实机回放/推理层修复）后，模型侧表现为**不是传统欠拟合，而是对 `observation.state` 严重过拟合（状态捷径记忆）**，导致推理时几乎忽略双路相机图像与自然语言指令。

### 为什么不是“传统欠拟合”？

- **训练曲线已完全收敛**：在 40 条示教（`13,548` 帧、`batch_size=36`、10,000 步 ≈ `26.57` epoch）的 `train.log` 中，loss 从第 100 步 `1.255` 一路单调下降至第 10,000 步 `0.029`（最后 3,000 步已呈平台期：`0.033 -> 0.030 -> 0.029`，梯度范数降至 `0.469`，学习率退火至 `2.5e-6`）。
- **训练集复现误差极低**：`checkpoint 010000` 在训练集抽检（`ep 0, 5, 15, 20, 25, 35`）上预测未来 50 步动作 chunk，6 关节平均 L1 误差仅 **`0.0342 rad`（约 `1.96°`）**，夹爪误差仅 **`1.90 mm`**。
- 因此问题不在“步数不够 / 学不动”，而在于继续延长步数只会把这 40 条轨迹背得更死，对跨位置与跨指令泛化毫无帮助。

### 四个叠加成因

1. **数据覆盖稀疏且轨迹在 7 维状态空间天然可分**
   - `merged_pickcube_v1` 仅含 40 条 episode（蓝方块 `task=0` 与红方块 `task=1` 各 20 条）。
   - 第 0 帧 6 个关节的最近邻 L2 距离为 `min=5.65°`、`median=10.61°`、`max=26.95°`。
   - 整条轨迹中，仅拿归一化 `observation.state`（完全不用图像与语言）在数据集内找最近邻（排除 `|dt|<=1`），有 **`92.6%`** 命中同一条 episode、**`99.5%`** 命中同一个 task，且 1-NN 动作 MSE 从总体方差 `0.0698` 直接降到 **`0.00027`**。
2. **训练无视觉增广**
   - 原始配置中 `dataset.image_transforms.enable` 为 `false`，26.6 个 epoch 在同一批静景视频上原样重复训练。
3. **视觉与 VLM 主干全冻结，且视觉空间分辨率低**
   - 配置同时开启 `freeze_vision_encoder: true` 与 `train_expert_only: true`，使 `vlm` 全部 `350,165,184` 参数（`vision_model` 86.4M + `connector` 11.8M + `text_model` 204.6M + `lm_head` 47.3M）处于冻结状态。
   - 依据 `SmolVLM2` 配置（`image_size=512`、`patch_size=16`、`scale_factor=4`），每路图像经 PixelShuffle 压缩后仅保留 **`8x8 = 64` 个视觉 token**，且无法通过微调适应本机桌面细节。
4. **状态投影与 Action Expert 全可训，形成优化捷径**
   - `train_state_proj: true` 解冻了 `model.state_proj`（`Linear(32 -> 960)`，`31,680` 参数），连同 `lm_expert`（`98,245,840` 参数）与 4 个动作/时间投影层共 `99,880,992` 参数可自由更新。
   - 梯度沿“最低阻力路径”迅速将 `observation.state` 编码成轨迹指纹：开头由 `state_0` 决定 50 步动作 chunk（`n_action_steps=50` 开环执行），到达 `state_50` 后又借状态反馈接续同一条记忆曲线。

### 排查与取证方法论（如何推导出上述结论）

遇到“loss 收敛但真机失效”时，可按以下 4 步可复用的诊断链逐步锁定根因，避免盲目调参或重训：

1. **先用 `piper-suite replay` 排除硬件与底层执行失真**：先验证从臂开环回放示教轨迹能否跟住目标位置、夹爪是否有延迟，确认执行链路无误后再把问题收敛到模型输出。
2. **查 `train.log` + 抽测训练集 chunk 误差，排除“传统欠拟合”**：若 loss 已降至平台期且训练集动作预测误差很小，说明模型容量与步数已足，单纯加步数只会加重过拟合。
3. **做单帧模态消融（关键分水岭）**：固定同一样本帧，每次只替换语言、替换图像、涂黑图像或替换/微扰 `observation.state`，比较输出动作 chunk 的平均 L1 变化量，直接量化模型到底在“听”哪一路输入。
4. **顺藤摸瓜审计数据与结构参数**：
   - **数据可分性（“瞎子 1-NN”测试）**：丢掉图像与语言，仅用归一化 `observation.state` 找最近邻（排除 `|dt|<=1`），统计同集命中率、同任务命中率与 1-NN 动作 MSE，判断状态空间是否本身就足以“查表认轨迹”；
   - **配置与参数审计**：核对保存的 `train_config.json`（确认增广、切分与冻结开关），遍历 `named_parameters()` 统计冻结与可训权重占比，并核算视觉编码与 PixelShuffle 压缩后的有效视觉 token 数。

---

## 2. 诊断与验收判据

重训或上线前，按以下 4 项定量判据判断模型是否脱离“状态背表”：

| 维度 | 检查工具 / 方法 | 异常表现（过拟合 / 状态捷径） | 合格判据 |
|---|---|---|---|
| **1. 硬件执行底线** | `piper-suite replay` | 位置跟踪滞后、夹爪延迟 > 1 s | 实机回放动作与示教轨迹对齐、夹爪响应正常（先排硬件再判模型） |
| **2. 训练/验证曲线** | Trackio（`eval_steps` + `eval_split`） | `train/loss` 持续下降至 `<0.05`，但 `eval/eval_loss` 横盘或反弹 | `eval/eval_loss` 随 `train/loss` 同步下降，按拐点前最优 checkpoint 选型 |
| **3. 留出集开环误差** | `piper-suite eval-offline` | 训练集chunk 误差 `< 2°`，未见留出集误差大幅飙升 | 留出集 `joints_mean_l1`、`gripper_l1` 处于可控区间且平滑度稳定 |
| **4. 输入敏感度消融** | 单帧前向控制变量对比 | 换图/涂黑图变化小，仅换 `observation.state` 变化极大 | 改语言指令（`red <-> blue`）与换目标物图像引起显著动作分叉；只调 `+0.02 rad` 起始状态不主导整段动作 |

**基线参考（`20261216_2145_pickcube_smolvla_1216_test01` 实测反例）**：
固定 `ep 0`（蓝方块）第 0 帧对比输出 50 步 chunk 平均 L1 变化量：改语言指令仅 `0.0092`、换 `ep 20` 图像为 `0.0480`、两路图像全涂黑为 `0.0544`，而**仅替换 `observation.state` 为 `ep 20` 高达 `0.1559`**（仅扰动 `+0.02 rad` 已有 `0.0179`）——明显处于“靠状态认轨迹、基本不看图/文”状态。

---

## 3. 整理与整改方法（由根到表）

### 3.1 数据覆盖与采集整理（最优先）

1. **禁止原地追加，采用“新采 + 原子合并”**：
   - `piper-suite data record` 与 `piper-suite data merge` 均禁止写入已有目录。
   - 若要复用原有旧数据，先跑 `piper-suite camera check-ref` 确认相机机位与分辨率、`fps` 一致；新采多点位红/蓝方块批次并通过 `piper-suite check dataset` 后，用 `piper-suite data merge` 合成新版本目录（如 `merged_pickcube_v2`），保留 `v1` 作对照。
2. **消除起点姿与任务类型的混杂绑定**：
   - 无需人工盯角度 range；在主臂旁设一个物理起始停靠位（如支架/桌面标记），每次 `READY` 顺手将主臂归位并张开夹爪，从臂会自然跟随回到接近的起始姿。
   - 在目标抓取区域内多点随机摆放方块，每类自然语言任务建议扩充至 50+ 条。

### 3.2 训练配置（YAML 原生直接可用）

已在 [`configs/experiments/smolvla_example.yaml`](../../configs/experiments/smolvla_example.yaml)（及 [02_正式训练](02_正式训练.md)）落地以下配置项：

1. **开启训练集 GPU 视觉增广（禁用 `hue`）**：
   - 启用 `dataset.image_transforms.enable: true`（`backend: gpu`、`max_num_transforms: 3`、`random_order: true`），组合亮度/对比度/饱和度/锐度与微幅 `RandomAffine`（`degrees: [-3.0, 3.0]`、`translate: [0.03, 0.03]`）；
   - 颜色区分任务务必设 **`hue.weight: 0.0`**，避免红/蓝方块发生色相漂移。验证集会自动保持无增广。
2. **开启训练中验证集监控（Trackio `eval/eval_loss`）**：
   - 设置 `dataset.eval_split: 0.15`（按每个 `task` 末尾留出 15% 集）+ 顶层 `eval_steps: 500` + `trackio.enable: true`；
   - 启动 `env -u ALL_PROXY -u all_proxy .venv/bin/trackio show --project lerobot` 即可实时对比 `train/loss` 与 `eval/eval_loss`；
   - *注：需排除特定坏集/批次时使用 LeRobot 原生 `dataset.exclude_episodes`，`train.py` 会将 `eval_split` 与 `exclude_episodes` 解析结果同步记录到 `train_manifest.json`，可直接配合 `piper-suite eval-offline` 评测。*

### 3.3 模型可训层与进阶抗状态捷径（按需启用）

各开关对应的详细逐层冻结表见 [02_正式训练 · SmolVLA 微调冻结开关与各层状态对照](02_正式训练.md#smolvla-微调冻结开关与各层状态对照)。若数据扩充与图像增广后仍出现“看图弱 / 不分颜色”，按顺序尝试：

1. **放开 `connector` 与 VLM 前 15 层适配本机视角（无需额外依赖）**：
   - 在 YAML 中设 `policy.train_expert_only: false`、`policy.freeze_vision_encoder: true`，适当降低学习率（如 `optimizer_lr: 3.0e-5` ~ `5.0e-5`），让 `vlm.model.connector`（11.8M）与 VLM 多模态层对齐双相机特征。
2. **使用 LoRA 微调 `connector` 与 VLM（需先在 `.venv` 安装 `peft`）**：
   - 当前 `.venv` 默认未安装 `peft`；安装后需设 `policy.use_peft: true` 并显式覆盖 `peft.target_modules`（因为 SmolVLA 默认 LoRA 目标不含 `vlm` 与 `connector`），同时通过 `peft.full_training_modules` 保留 `state_proj`、`action_*_proj` 完整可训。
3. **堵死 `observation.state` 捷径（当前 `lerobot==0.7.1` 需改代码）**：
   - 当前版本原生没有 `state_noise` / `state_dropout` YAML 参数。如需彻底抑制状态记忆，可在训练封装中仅在 `policy.training` 时对归一化后的 `observation.state` 注入轻微高斯噪声或随机 State Dropout（不改代码时仅能用 `policy.train_state_proj: false` 做对照测试）。

### 3.4 措施之间的协同机制：为什么“多采 + 图像增广”必须接力配合？

1. **视觉增广能堵住“背死图”的次级捷径，但无法单独堵住 `state` 捷径**：
   - 无增广时，同一帧像素在几十个 epoch 里完全不变，模型容易记死整图亮度、背景反光或角落纹理，而不去定位目标物；
   - 加入亮度/对比度/饱和度与微幅仿射抖动后，绝对像素值与固定背景坐标失效，被迫依赖相对夹爪/目标物与显著颜色特征；
   - **但若 `observation.state` 本身仍可无冲突地唯一区分每条轨迹，单把图像变“吵”反而可能让梯度更加信任丝毫不动的 `state` 通路**。
2. **两棒接力才构成完整闭环**：
   - **第一棒（多位置覆盖 + 统一起点停靠位 / 或状态加噪）**：让相同或接近的 `observation.state` 在训练集里对应多个不同方块位置与不同任务，打破状态“轨迹指纹”，逼模型**不得不去看图和语言消歧**；
   - **第二棒（克制的在线图像增广）**：在模型被迫看图之后，堵死“死记静态截图”的次级捷径。其中 `RandomAffine` 需限制在微幅范围（`degrees: [-3.0, 3.0]`、`translate: [0.03, 0.03]`），既能打散像素记忆与模拟相机微小晃动，又不会破坏桌面抓取所需的绝对空间位置对应关系；颜色敏感任务必须保持 `hue.weight: 0.0`。

---

## 4. 诊断实操命令（可直接复制执行）

先设置环境变量指向待排查的数据集、运行目录与 checkpoint：

```bash
export DS=/abs/path/to/dataset
export RUN_DIR=/abs/path/to/train_log/<YYYYMMDD_HHMM>_<run_name>
export CKPT="$RUN_DIR/train_out/checkpoints/last/pretrained_model"
```

### 4.1 硬件底线与收敛健康检查

```bash
# 1) 实机回放 1 集确认硬件跟踪与夹爪延迟正常（先确保从臂在起点容差内）
piper-suite replay --dataset "$DS" --episode 0 --record

# 2) 查看 train.log 末尾训练步的 loss / grad_norm / lr 收敛情况
grep "loss:" "$RUN_DIR/train.log" | tail -n 15

# 3) 打开 Trackio 看板对照 train/loss 与 eval/eval_loss
env -u ALL_PROXY -u all_proxy .venv/bin/trackio show --project lerobot

# 4) 离线评估验证集开环分关节 L1 误差
piper-suite eval-offline --config configs/experiments/eval.local.yaml
```

### 4.2 单帧模态敏感度消融（检验是否“只认 state 不看图/文”）

```bash
.venv/bin/python -c '
import os, torch, numpy as np
from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy
from lerobot.policies.factory import make_pre_post_processors
from lerobot.datasets.lerobot_dataset import LeRobotDataset

ds_root, ckpt = os.environ["DS"], os.environ["CKPT"]
pol = SmolVLAPolicy.from_pretrained(ckpt).to("cuda").eval()
pre, post = make_pre_post_processors(pol.config, pretrained_path=ckpt)
ds = LeRobotDataset(repo_id="diag", root=ds_root)
ep_tasks = ds.meta.episodes["tasks"]
ep_a = 0
ep_b = next((i for i, t in enumerate(ep_tasks) if t != ep_tasks[0]), len(ep_tasks) - 1)
sa = ds[int(ds.meta.episodes["dataset_from_index"][ep_a])]
sb = ds[int(ds.meta.episodes["dataset_from_index"][ep_b])]

def pred(sample):
    b = {}
    for k, v in sample.items():
        if k.startswith("observation."):
            km = {"observation.images.external": "observation.images.camera1", "observation.images.wrist": "observation.images.camera2"}.get(k, k)
            b[km] = (v if torch.is_tensor(v) else torch.tensor(v)).unsqueeze(0)
        elif k == "task":
            b["task"] = [v]
    with torch.no_grad():
        torch.manual_seed(0)
        return post(pol.predict_action_chunk(pre(b)))[0].cpu().numpy()

a0 = pred(sa)
for label, mod in [
    ("change language",  {**sa, "task": sb["task"]}),
    ("swap images",      {**sa, "observation.images.external": sb["observation.images.external"], "observation.images.wrist": sb["observation.images.wrist"]}),
    ("black images",     {**sa, "observation.images.external": torch.zeros_like(sa["observation.images.external"]), "observation.images.wrist": torch.zeros_like(sa["observation.images.wrist"])}),
    ("swap state",       {**sa, "observation.state": sb["observation.state"]}),
    ("perturb +0.02rad", {**sa, "observation.state": sa["observation.state"] + torch.tensor([0.02]*6 + [0.0])}),
]:
    print(f"{label:18s}: L1_diff={np.abs(pred(mod) - a0).mean():.4f}")
'
```

*(健康预期：`change language` 与 `swap images` / `black images` 的 `L1_diff` 应显著大于 `perturb +0.02rad`，且不应出现 `swap state` 远大于 `swap images` 的现象。)*

### 4.3 数据集状态可分性（“瞎子 1-NN”）与冻结参数审计

```bash
# 1) 不看图和语言，检查仅凭 7 维 observation.state 是否足以区分集号/任务并预测动作
.venv/bin/python -c '
import os, glob, numpy as np, pandas as pd
ds = os.environ["DS"]
files = sorted(glob.glob(f"{ds}/data/chunk-*/*.parquet"))
df = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True).sort_values(["episode_index", "frame_index"])
by_ep = list(df.groupby("episode_index"))
init_j = np.rad2deg(np.stack([np.asarray(g["observation.state"].iloc[0])[:6] for _, g in by_ep]))
d0 = np.linalg.norm(init_j[:, None, :] - init_j[None, :, :], axis=-1)
np.fill_diagonal(d0, np.inf)
nn0 = d0.min(axis=1)
print(f"t=0 6-joint NN dist (deg): min={nn0.min():.2f}, median={np.median(nn0):.2f}, max={nn0.max():.2f}")

S, A = np.stack(df["observation.state"].to_numpy()), np.stack(df["action"].to_numpy())
ep, tk, fr = df["episode_index"].to_numpy(), df["task_index"].to_numpy(), df["frame_index"].to_numpy()
Sn = (S - S.mean(0)) / (S.std(0) + 1e-8)
idx = np.random.default_rng(0).choice(len(S), size=min(1000, len(S)), replace=False)
dmat = np.linalg.norm(Sn[idx, None, :] - Sn[None, :, :], axis=-1)
same_t = (ep[idx, None] == ep[None, :]) & (np.abs(fr[idx, None] - fr[None, :]) <= 1)
nn = np.where(same_t, np.inf, dmat).argmin(axis=1)
print(f"State-only 1-NN: same_ep={(ep[idx]==ep[nn]).mean():.3f}, same_task={(tk[idx]==tk[nn]).mean():.3f}, act_MSE={np.mean((A[idx]-A[nn])**2):.5f} (var={np.mean((A-A.mean(0))**2):.4f})")
'

# 2) 核对实际冻结开关（train_config.json）与 VLM 可训参数量
grep -E '"freeze_vision_encoder"|"train_expert_only"|"train_state_proj"|"eval_split"|"enable"' "$CKPT/train_config.json"
.venv/bin/python -c '
import os
from lerobot.policies.smolvla.modeling_smolvla import SmolVLAPolicy
pol = SmolVLAPolicy.from_pretrained(os.environ["CKPT"])
pol.model.set_requires_grad()
pol.model.vlm_with_expert.set_requires_grad()
tot = sum(p.numel() for p in pol.parameters())
tr = sum(p.numel() for p in pol.parameters() if p.requires_grad)
vlm_tr = sum(p.numel() for p in pol.model.vlm_with_expert.vlm.parameters() if p.requires_grad)
print(f"total={tot:,}, trainable={tr:,}, vlm_trainable={vlm_tr:,}")
'
```
