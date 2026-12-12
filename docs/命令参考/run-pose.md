# run/pose.sh

姿态操作：读当前位姿、按数据集算目标、低速步进、失能与保持。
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
| `--goto` | 是 | 从当前位姿线性插值到目标，每步 `--step-deg`、间隔 `--period-ms` |
| `--release` | 否（改状态） | `DisablePiper()`，臂变软，可手扶摆位 |
| `--hold` | 是（使能） | 先把当前位姿发成目标，再 `EnablePiper()` |

## 选项

| 选项 | 说明 |
|---|---|
| `--target <7 个数>` | 6 关节（度）+ 夹爪（mm），逗号分隔 |
| `--from-dataset <目录>` | 用数据集各集 `frame_index=0` 的 `observation.state` 均值当目标 |
| `--episodes <列表>` | 参与平均的 episode，逗号分隔；默认全部 |
| `--tol <度>` | `--show` 的容差，默认 15 |
| `--step-deg <度>` | `--goto` 每步步长，默认 1.0 |
| `--period-ms <毫秒>` | `--goto` 每步间隔，默认 100 |
| `--speed <百分比>` | `--goto` / `--hold` 的固件速度，默认 10 |
| `--can <名称>` | CAN 接口，默认 `PIPER_CAN` |
| `--dry-run` | `--goto` 只打印计划，不动臂 |
| `--yes` | 跳过终端确认（脚本里用） |
| `-h, --help` | 显示帮助并退出 |

## 行为与判据

- `--show`：退出 0 表示最大关节偏差 ≤ `--tol`；1 表示超出，需要摆位。
- `--goto`：先校验目标在机械限位内（越界直接退出 3），再打印步数与预计秒数；
  输入 `GOTO` 才开始。它会先把当前位姿发成目标再使能，避免使能瞬间跳变。
  运行中每步回读实际位置，**1.5 s 没有位移**判为卡住/不可达并停发；超过预计时长 3 倍也停发。
  Ctrl-C 停在当前位姿，不会继续走完插值。
  **夹爪只在动之前设一次**：与当前宽度差超过 0.5 mm 时先发一帧把夹爪设到目标宽度，
  之后步进全程不再下发 `0x159`。它每帧都带 `enable + clear_err`，跟着 10 Hz 步进重复发，
  夹爪就会反复使能，表现为持续抽动。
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
