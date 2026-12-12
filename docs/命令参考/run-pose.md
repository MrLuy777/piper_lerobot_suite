# run/pose.sh

姿态操作：读当前位姿、按数据集算目标、下发目标、失能与保持。
脚本：[scripts/run/pose.sh](../../scripts/run/pose.sh)

## 用途

把“摆到训练起始位姿”变成可执行动作。`--show` 只读；`--goto` / `--release` / `--hold`
会改变臂的状态，必须显式指定动作并在终端输入动作词确认。

## 用法

```bash
scripts/run/pose.sh --show
scripts/run/pose.sh --show --from-dataset <数据集根>
scripts/run/pose.sh --goto --from-dataset <数据集根> --dry-run
scripts/run/pose.sh --goto --target "82.6,89.5,-67.5,4.9,63.5,14.8,61.4"
scripts/run/pose.sh --release
scripts/run/pose.sh --hold
```

## 动作

| 动作 | 是否动臂 | 说明 |
|---|---|---|
| `--show`（默认） | 否 | 打印当前位姿；给了目标就打印偏差，按 `--tol` 判定 |
| `--goto` | 是 | 一次下发目标，由固件按 `--speed` 插值；轮询到位或判卡死 |
| `--release` | 否（改状态） | `DisablePiper()`，臂变软，可手扶摆位 |
| `--hold` | 是（使能） | 先把当前位姿发成目标，再 `EnablePiper()` |

## 选项

| 选项 | 说明 |
|---|---|
| `--target <7 个数>` | 6 关节（度）+ 夹爪（mm），逗号分隔 |
| `--from-dataset <目录>` | 用数据集各集 `frame_index=0` 的 `observation.state` 均值当目标 |
| `--episodes <列表>` | 参与平均的 episode，逗号分隔；默认全部 |
| `--tol <度>` | `--show` 的容差，默认 15 |
| `--speed <百分比>` | `--goto` / `--hold` 的固件速度，默认 10 |
| `--can <名称>` | CAN 接口，默认 `PIPER_CAN` |
| `--dry-run` | `--goto` 只打印计划，不动臂 |
| `--yes` | 跳过终端确认（脚本里用） |
| `-h, --help` | 显示帮助并退出 |

## `--speed` 参考

`--speed` 就是固件的 `move_spd_rate_ctrl`，0–100 的百分比，乘在**关节速度上限**上，
不是末端速度。本机固件 `S-V1.9-1` 上报 `max_joint_spd = 300`；该字段从 V1.5-8 起单位是
0.01 rad/s，即上限 **3.0 rad/s ≈ 172 °/s**（V1.5-8 之前是 0.001 rad/s，同一数值要小十倍）。

| `--speed` | 关节速度（约） | 转 90° 理论用时 | 用途 |
|---|---|---|---|
| 5 | 8.6 °/s | 10.5 s | 第一次摆位；臂靠近桌面或工作空间边缘 |
| 10 | 17.2 °/s | 5.2 s | 默认值，常规摆位 |
| 20 | 34.4 °/s | 2.6 s | 空载、路径已确认不会扫到东西 |
| 30 | 51.6 °/s | 1.7 s | 不建议：急停反应 0.5 s 就是 26° 位移 |
| ≥50 | ≥86 °/s | <1.1 s | 不要用于摆位 |

实际用时比表格长——固件还有加减速限制。`--goto` 结束时打印的「用时 / 平均 °/s」是本机真实值，
按它校正上表。标定一次就够：

```bash
scripts/run/pose.sh --goto --target "82.6,89.5,-67.5,4.9,63.5,14.8,61.4" --speed 10
```

## 行为与判据

- `--show`：退出 0 表示最大关节偏差 ≤ `--tol`；1 表示超出，需要摆位。
- `--goto`：先校验目标在机械限位内（越界直接退出 3），打印最大位移与速度，输入 `GOTO` 才开始。
  它先把当前位姿发成目标再使能，避免使能瞬间跳变；然后**一次下发目标**，由固件按 `--speed`
  插值。不要逐帧喂中间目标——固件对每个目标都做一次「加速 → 减速到 0」，1° 在 10% 速度下
  55 ms 就走完，剩下的时间停着等下一帧，看起来就是 10 Hz 顿挫。
  运行中每 100 ms 回读：到位（≤0.5°）结束；**2 s 没有位移**判卡住/不可达并停发；超时也停发。
  Ctrl-C 停在当前位姿。
  **夹爪只在动之前设一次**：与当前宽度差超过 0.5 mm 时先发一帧把夹爪设到目标宽度，
  之后全程不再下发 `0x159`。它每帧都带 `enable + clear_err`，跟着运动重复发会让夹爪反复使能。
- `--release`：输入 `RELEASE` 后失能，并回读确认没有残余使能。
- `--hold`：输入 `HOLD` 后以当前位姿使能，5 s 内未全使能判失败。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 成功（`--show` 表示偏差在容差内） |
| 1 | 偏差超容差 / 用户取消 / 卡住 / 超时 / 使能失败 |
| 2 | 用法错误 |
| 3 | 目标越界或数据集不可读 |
| 130 | Ctrl-C 中断 |

## 示例

```bash
DS=../piper_act_datasets/PickCubeFromCenter/20261211_1949_PickCubeFromCenter_Yellow
scripts/run/pose.sh --show --from-dataset "$DS"        # 先看差多少
scripts/run/pose.sh --goto --from-dataset "$DS" --dry-run
scripts/run/pose.sh --goto --from-dataset "$DS"        # 输入 GOTO

# 手扶：失能 → 拖 → 使能 → 看差
scripts/run/pose.sh --release                          # 输入 RELEASE
scripts/run/pose.sh --hold                             # 拖好后输入 HOLD
scripts/run/pose.sh --show --from-dataset "$DS"
```

## 失败处理

- `--show` 退出 1 → 正常，说明还没摆位，走 `--goto` 或 `--release`+`--hold`；
- `--goto` 报“卡住” → 目标不可达（撞限位、线缆拉住、负载过大），停发后先查姿态与工作空间；
- `--release` 报仍有使能 → 再执行一次；仍不行就断开 24V（臂会塌，先托住）；
- `--hold` 报使能失败 → 查 `GetArmEnableStatus`、急停是否被按下；
- `--from-dataset` 报不是数据集 → 目录要指到 `meta/`、`data/` 的上一层。

## 所属步骤

[03_模型推理/02_单从臂接入](../03_模型推理/02_单从臂接入.md) 第 4 节
