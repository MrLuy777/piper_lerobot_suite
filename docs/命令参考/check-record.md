# check/record.sh

采集前验收。脚本：[scripts/check/record.sh](../../scripts/check/record.sh)

## 用途

确认采集器代码没退化、相机配置可解析、CAN 链路已 UP。不录数据、不写盘、不打开相机。

## 用法

```bash
scripts/check/record.sh
scripts/check/record.sh --help
```

## 选项

| 选项 | 说明 |
|---|---|
| `-h, --help` | 显示帮助并退出 |

## 检查项

| # | 检查 | 通过判据 |
|---|---|---|
| 1 | 采集器离线用例 | `tests/test_piper_collect.py` + `tests/test_sampling_timing.py` 全绿 |
| 2 | 相机配置 | `configs/cameras.toml` 可解析、两路节点存在、取图参数一致 |
| 3 | CAN 链路 | `PIPER_CAN` 为 `state UP` |

## 退出码

| 码 | 含义 |
|---|---|
| 0 | 可以开始采集 |
| 1 | 用例失败 / 配置缺失 / 链路未 UP |

## 示例

```bash
scripts/check/record.sh && scripts/run/record.sh --episodes 3
```

## 失败处理

- 用例失败 → 先修采集器或时序逻辑，不要上真机硬试；
- 相机配置报错 → 见 [check-config](check-config.md) 与 [03_硬件信息](../00_环境配置/03_硬件信息.md)；
- CAN 未 UP → 见 [check-can](check-can.md) 的 `ip link set` 三步。

## 所属步骤

[01_数据采集/03_正式采集](../01_数据采集/03_正式采集.md)
