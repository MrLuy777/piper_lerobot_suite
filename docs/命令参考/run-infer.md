# run/infer.sh

实机推理：影子（只记录、不下发）与闭环（`--execute` 才写控制帧）。
脚本：[scripts/run/infer.sh](../../scripts/run/infer.sh)

## 用途

把训练好的 ACT 策略放回单从臂：只读状态与双相机 → 构造 checkpoint 要的 8 路观测 →
按控制频率跑 `predict_action`。影子一帧控制帧都不写；闭环才写 `0x151/0x155/0x159`。

口径对齐 ACT 原仓 `imitate_episodes.py` 的 `eval_bc()`：每 `n_action_steps` 步重规划一次、
整块开环执行，默认 `n_action_steps = chunk_size`；一集固定时长、固定起点，结束后人工判成功。

本仓另外加的安全逻辑（ACT 原仓没有）：动作先裁到「训练包络 ∩ 机械限位」，再按上一条实际
下发做单步限幅；先发当前位姿再使能；state 超时 100 ms 停发；连续限幅超限停机；Ctrl-C 停发
并保持。

## 用法

```bash
CK=../runs/20261211_2008_PickCubeFromCenter_Yellow/train_out/checkpoints/036000/pretrained_model
scripts/run/infer.sh --checkpoint "$CK" --plan                 # 只校验契约与包络，不碰硬件
scripts/run/infer.sh --checkpoint "$CK"                        # 影子 1 集：20 s、30 Hz
scripts/run/infer.sh --checkpoint "$CK" --action-stream idle   # 影子另一组动作流填法
scripts/run/infer.sh --checkpoint "$CK" --execute              # 闭环，输入 ROLLOUT 才开始动
scripts/run/infer.sh --checkpoint "$CK" --execute --record     # 同时存每集 mp4
scripts/run/infer.sh --checkpoint "$CK" --execute --episodes 5 --label success
```

`--plan` 不打开 CAN、不打开相机、不创建运行目录，只读 checkpoint 与数据集的元数据。

选项校验只有一处：`scripts/run/infer.sh` 把参数原样透传给 `scripts/lib/infer.py`，bash 只
多看一个 `--plan`（决定要不要读相机配置）。不要在 shell 里加选项白名单——2026-12-12 加过一次，
`--action-stream` 被当成未知参数，脚本 0.05 s 就退出了。

## 两种模式

| 模式 | 命令 | 写控制帧 | 动作流填法 |
|---|---|---|---|
| 影子 | 默认 | 否 | `--action-stream overlap`（与状态流重合）或 `idle`（冻结首帧） |
| 闭环 | `--execute` | 是 | 固定用「自己上一条下发的指令」 |

## 选项

| 选项 | 说明 |
|---|---|
| `--checkpoint <路径>` | 必填；`.../checkpoints/<step>/pretrained_model` |
| `--plan` | 只校验 checkpoint 契约与包络，不碰硬件 |
| `--execute` | 闭环下发；不加为影子 |
| `--dataset <目录>` | 包络来源；默认从 checkpoint 的 `train_config.json` 推 |
| `--fps <Hz>` | 控制频率，默认 30（数据集 fps） |
| `--seconds <秒>` | 每集时长，默认 20；`0` = 不限 |
| `--episodes <N>` | 集数，默认 1 |
| `--n-action-steps <N>` | 每多少步重规划一次，默认 `chunk_size` |
| `--device auto\|cpu\|cuda` | 默认 auto（CUDA 可用就 cuda） |
| `--action-stream overlap\|idle` | 影子期动作流填法，默认 overlap；闭环忽略 |
| `--label success\|fail` | 本集结果；不给就在终端问 |
| `--no-label` | 不判本集结果 |
| `--record` | 每集存 `episode<N>.mp4`（external 与 wrist 左右拼接） |
| `--seed <N>` | 默认 1000（与 ACT 原仓 eval 一致） |
| `--can <名称>` | CAN 接口，默认 `PIPER_CAN` |
| `--run-dir <目录>` | 指定运行目录；默认 `captures/<时间戳>_infer_<模式>_<步数>` |
| `--captures-dir <目录>` | 运行目录的父目录，默认 `PIPER_CAPTURES_DIR` |
| `--speed-mode auto\|fixed` | 默认 auto：每拍按本拍位移算速度，让固件用满一个控制周期；fixed：固定 `--speed` |
| `--speed <百分比>` | fixed 模式的目标速度；auto 模式下作为上限，默认 50 |
| `--speed-min <百分比>` | auto 模式的速度下限，默认 3 |
| `--speed-gain <系数>` | auto 模式的速度余量，跟不住时调大，默认 1.0 |
| `--max-joint-spd <rad/s>` | 固件 100% 速度对应的关节上限，默认 3.0（换算见 [run-pose](run-pose.md)） |
| `--state-timeout <秒>` | state 超时停发，默认 0.1 |
| `--wait-fresh <秒>` | 开跑前等 state 既新鲜、帧率又稳（≥100 Hz）的时限，默认 2 |
| `--camera-timeout <秒>` | 相机帧超时停发，默认 0.2 |
| `--joint-step <rad>` | 单步限幅，默认 0.05 |
| `--gripper-step <m>` | 单步限幅，默认 0.01 |
| `--max-clip-streak <N>` | 连续限幅多少步停机，默认 10 |
| `--predict-limit-ms <ms>` | 单次推理硬门限，默认 1000 |
| `--gripper-effort <0.001N·m>` | 夹爪力矩，默认 1000（1 N·m） |
| `--gripper-interval <秒>` | 两次夹爪目标的最小间隔，默认 0.3 |
| `--gripper-deadband <m>` | 夹爪目标死区，默认 0.0005 |
| `--no-gripper` | 闭环时全程不动夹爪（只留启动那一次） |
| `--yes` | 跳过 ROLLOUT 确认 |
| `-h, --help` | 显示帮助并退出 |

## 判据

| 项 | 判据 | 数据源 | 状态 |
|---|---|---|---|
| 契约对齐 | 8 路 key 与 `input_features` 完全一致，图像 `(3, 480, 640)` | 启动即校验，不符退出 3 | 已验证（只读核对） |
| 限位生效 | 输出落在「训练包络 ∩ 机械限位」内 | `infer_summary.json` 的 `limits` | 已验证（用例） |
| 单步位移 | 关节 ≤0.05 rad、夹爪 ≤0.01 m | `infer.jsonl` 的 `clip.step` | 已验证（用例） |
| 延迟 | 一个 chunk 周期内完成一次推理（30 Hz × 50 步 = 1.67 s ≫ 179 ms） | `predict_ms.p95`、`late_steps` | 待测 |
| 不中断 | 1 集 20 s 不触发 stale / camera_stale / clip_streak | `stop_reason` | 待测 |
| 跟踪 | 实际 state 与指令的偏差 ≤ 待定 | `infer.jsonl` 的 `state` / `cmd` | 待定 |
| 成功率 | ACT 原仓口径：每集人工判成功，算比例 | `episodes[].success` | 待定 |

## 产物

`captures/<run>/` 下：

- `infer.jsonl`：每步一行。`i`、`ep_s`、`refill`（本步是否重跑 chunk）、`predict_ms`、
  `step_ms`、`stream_age[4]`、`camera_age[2]`、`hz[4]`、`state[7]`、`action[7]`（策略原始输出）、
  `cmd[7]`（包络 + 单步限幅后的实际目标）、`clip{limit,step,streak}`、`sent`、`gripper_sent`。
- `infer_summary.json`：`mode`、`checkpoint`、`dataset`、`device`、`fps`、`chunk_size`、
  `n_action_steps`、`limits`、`dataset_action_band`（数据集 action 的 `q01`/`q99`）、
  `episodes[]`（`steps`、`ach_fps`、`predict_ms{p50,p95,max}`、`late_steps`（跳过的控制拍数，
  不是超时次数）、`refill_steps`、`clip`（含 `hit_positions`：限幅触发落在 chunk 内第几帧）、
  `action`、`first_chunk`、`cmd`、`stop_reason`、`stop_detail`、`success`）、`success_rate`。
  `action` / `first_chunk` / `cmd` 都是逐维 `min`/`max`/`mean`/`std` 与 `outside_q01_q99`
  （越出数据集 q01–q99 的步数）。影子只判 `first_chunk`：从第 2 个 chunk 起 state 冻结、
  episode 时间还在走，属分布外输入；两组影子的对比判据见
  [04_实机推理 3.1](../03_模型推理/04_实机推理.md)。
- `episode<N>.mp4`：只在 `--record` 时生成。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 每集都正常跑完（`stop_reason=done`） |
| 1 | 运行期失败；安全停机（`stale` / `camera_stale` / `clip_streak` / `predict_timeout`）也算失败；没输入 ROLLOUT |
| 2 | 参数错误：未知选项、缺 `--checkpoint`、取值不合法（如 `--fps 0`），全部由 argparse 拒绝 |
| 3 | checkpoint 契约、包络或数据集不合法 |
| 130 | Ctrl-C：已停发并保持，臂仍使能 |

停机原因写 `stop_reason`；`stop_detail` 带停机那一刻的 `state_age` / `camera_age`；
异常文本写 `error`。终端关了也能从 `infer_summary.json` 查到死因。

## 示例

```bash
CK=../runs/20261211_2008_PickCubeFromCenter_Yellow/train_out/checkpoints/036000/pretrained_model

# 1) 先只校验：契约、包络、节奏
scripts/run/infer.sh --checkpoint "$CK" --plan

# 2) 影子一集，看动作幅度与延迟
scripts/run/infer.sh --checkpoint "$CK"
python - <<'PY'
import json, pathlib
run = sorted(pathlib.Path("captures").glob("*_infer_shadow_*"))[-1]
print(json.loads((run / "infer_summary.json").read_text())["episodes"])
PY

# 3) 影子另一组填法，比哪组更贴数据集
scripts/run/infer.sh --checkpoint "$CK" --action-stream idle

# 4) 闭环，带录像
scripts/run/infer.sh --checkpoint "$CK" --execute --record
```

## 失败处理

- `启动即退出 1：[失败] state 流 2 s 内没等到新鲜且稳定的帧` → CAN 没通、从臂没上电，或 SDK
  帧率估计还没收敛（打印里有 `age` 与 `Hz`），先跑
  `scripts/check/state.sh`、`scripts/check/can.sh`；
- `第一步就停 stale` → 看 `stop_detail.state_age`：`~1e9` 说明一帧都没收到（时间戳 0）；
  `0.1–1 s` 说明帧过期（丢帧或 SDK 读线程卡）；脚本取帧顺序是「先相机、后状态」，
  不要改回去；
- `终端关掉、输出丢了` → 跑的时候接 `| tee captures/infer_<模式>.log`；死因也在
  `infer_summary.json` 的 `error` / `stop_detail` 里；
- `退出 2：unrecognized arguments` → 选项拼错或本版没有该选项，对照上面的选项表；
- `退出 3：checkpoint 契约不符` → checkpoint 与采集器 schema 不匹配，换 checkpoint；
- `退出 3：包络与机械限位不相交` → `stats.json` 的 action 统计与这批数据不符，核对
  `--dataset` 指对了没有；
- `停：stale` → CAN 丢帧或 SDK 读线程断了，先跑 `scripts/check/state.sh`；
- `停：camera_stale` → 相机掉线或帧率掉到 5 Hz 以下，`v4l2-ctl` 看节点还在不在；
- `停：clip_streak` → 策略输出长期超包络，回影子看 `action` 与 `cmd` 差在哪一维；
- `停：predict_timeout` → 单次推理超过 1 s，换 GPU 或降 `--fps`；
- 动作几乎不动、贴着当前位姿 → 观测对接错了，回
  [02_单从臂接入](../03_模型推理/02_单从臂接入.md) 第 5 节；
- 动作慢一倍、抓取时机整体后移 → 控制频率低于数据集 fps，改回 `--fps 30`；
- `机械臂抽动 / 一顿一顿` → 先看 summary 的 `speed_mode`：`fixed` 且速度远大于本拍位移所需时
  必然“冲一下就停”（与 GOTO 的顿挫同源）；`auto` 下跟不住就把 `--speed-gain` 调大一点。
  `infer.jsonl` 每帧记了实际下发的 `speed`；
- 使能瞬间跳 → 没有先发当前位姿；脚本已内置该顺序，出现就要查是不是又被手动 `--hold` 打断。

## 所属步骤

[03_模型推理/04_实机推理](../03_模型推理/04_实机推理.md)
