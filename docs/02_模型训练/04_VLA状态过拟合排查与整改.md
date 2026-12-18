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
