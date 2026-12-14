# check/state.sh

从臂只读状态检查。脚本：[scripts/check/state.sh](../../scripts/check/state.sh)

## 用途

确认从臂反馈流健康：关节/夹爪帧率、时间戳新旧、夹爪宽度模式、关节机械限位、`err_code`。
只读：`ConnectPort(piper_init=False)`，不发使能、不回零、不切模式、不改主从角色。

## 用法

```bash
scripts/check/state.sh
scripts/check/state.sh --can can0 --wait 3
scripts/check/state.sh --joints-only
scripts/check/state.sh --help
```

## 选项

| 选项 | 说明 |
|---|---|
| `--can <名称>` | CAN 接口，默认读取 `configs/machine.toml`（缺省回退 `can0`） |
| `--wait <秒>` | 等待首帧的最长时间，默认 `2.0` |
| `--joints-only` | 只打印当前关节角（度）与夹爪（mm），不判 PASS/FAIL |
| `-h, --help` | 显示本帮助并退出 |

## 判据

| 项 | 期望 |
|---|---|
| 关节流 | ≥150 Hz（正常 200） |
| 夹爪流 | ≥150 Hz（正常 200） |
| 时间戳 age | 0 ≤ age ≤ 0.2 s |
| 夹爪模式 | `WIDTH`（`0`） |
| 六关节 | 在机械限位内（±1° 容差） |
| `err_code` | `0` |

使能状态、`ctrl_mode`、`motion_status` 只打印、不判定：上一轮遗留的
`REACH_TARGET_POS_FAILED` 会在下发一个可达目标后自行清除。

限位留 1° 容差：零位附近固件会报出 `j2=-0.2°`、`j3=+0.3°` 这类偏移，“到位失败”也是同一原因。

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 状态健康 |
| 1 | 任一判据失败 |
| 2 | 用法错误 |

## 示例

```bash
scripts/check/state.sh
scripts/check/state.sh --joints-only
```

## 失败处理

- 帧率为 0 → 从臂没上电或总线没通，先跑 `scripts/check/can.sh` 与 `candump`；
- 夹爪不是 `WIDTH` → 量程是角度而不是宽度，观测与动作的 µm 换算不成立，换宽度模式后重测；
- 关节超出限位 1° 以上 → 先摆位，不要用策略把臂拉回来；
- age 过大 → SDK 读线程没跟上，查 `ConnectPort` 是否真的成功。

## 所属步骤

[03_模型推理/02_单从臂接入](../03_模型推理/02_单从臂接入.md)
