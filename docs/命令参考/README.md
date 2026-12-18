# 命令参考

> 主入口已收敛为统一 CLI **`piper-suite <command>`**（执行 `piper-suite --help` 或 `piper-suite <command> --help` 查看实时参数）；原有 `scripts/` 已瘦身为对 `piper-suite` 的极薄转发。

| 子命令 / 兼容脚本 | 说明 | 所属步骤 |
|---|---|---|
| [setup](setup.md) | 一键安装系统工具链、`.venv` 依赖与配置模板 | 00/01 软件环境 |
| [activate](activate.md) | 进入项目环境（必须 `source`） | 00/01 软件环境 |
| `piper-suite check env`（[check-env](check-env.md)） | 软件环境、依赖隔离与系统工具链自检 | 00/01 软件环境 |
| [check-devices](check-devices.md) | 硬件设备节点检查 | 00/02 组装与上电 |
| `piper-suite check config`（[check-config](check-config.md)） | `machine.toml` 配置与设备节点校验 | 00/03 硬件信息 |
| `piper-suite check can`（[check-can](check-can.md)） | CAN 链路检查 | 00/04 CAN 链路 |
| `piper-suite check camera`（[check-camera](check-camera.md)） | 单从臂纯相机独立取图与 skew 检查 | 00/03 / 03/02 |
| `piper-suite camera register-ref`（[camera-register-ref](camera-register-ref.md)） | 登记固定外部相机的 ArUco 基准 | 01/05 固定相机位姿校准 |
| `piper-suite camera check-ref`（[camera-check-ref](camera-check-ref.md)） | 外部相机偏移检测与实时叠加预览 | 01/05 固定相机位姿校准 |
| `piper-suite check state`（[check-state](check-state.md)） | 从臂状态检查（只读） | 03/02 单从臂接入 |
| `piper-suite pose`（[run-pose](run-pose.md)） | 姿态查看 / 下发目标 / 失能 / 保持 | 03/02 单从臂接入 |
| `piper-suite check probe`（[check-probe](check-probe.md)） | 冒烟检查（四路 CAN + 两路相机） | 01/01 冒烟 |
| [check-record](check-record.md) | 采集前硬件与配置联合验收 | 01/03 正式采集 |
| `piper-suite data record`（[run-record](run-record.md)） | 只读采集标准 3 路数据集 | 01/03 正式采集 |
| `piper-suite check dataset`（[check-dataset](check-dataset.md)） | 数据集完整性与强制标注校验 | 01/04 校验与归档 |
| `piper-suite check policy`（[check-policy](check-policy.md)） | 只读检查 checkpoint 特征契约、动作维度与分块参数 | 03/02 单从臂接入 |
| `piper-suite data promote`（[run-promote](run-promote.md)） | 数据集归档 | 01/04 校验与归档 |
| `piper-suite data merge`（[run-merge](run-merge.md)） | 多数据集合并并重建注解 | 01/06 多数据集合并 |
| `piper-suite data split`（[data-split](data-split.md)） | 按索引 / `layout_id` / `goal_region` 分层切分 | 02/02 正式训练 |
| `piper-suite train`（[run-train-act](run-train-act.md) / `train_smolvla.sh`） | 基于 YAML 实验配置的正式训练（ACT / SmolVLA） | 02/02 正式训练 |
| `piper-suite train-smoke`（[run-train-smoke](run-train-smoke.md)） | 免 YAML 快速训练烟测 | 02/01 训练烟测 |
| `piper-suite eval-offline`（[run-eval-offline](run-eval-offline.md)） | 离线多维开环误差评估 | 02/03 离线评估 |
| `piper-suite replay`（[run-replay](run-replay.md)） | 数据集开环轨迹回放验证 | 03/03 回放 |
| `piper-suite infer`（[run-infer](run-infer.md)） | 实机推理（影子 / 闭环）与失败归因 | 03/04 实机推理 |
| [lib](lib.md) | `scripts/lib.sh` 轻量转发辅助 | 全部 |

## 统一退出码约定

- `0`：成功
- `1`：运行期 / 硬件通信 / 执行失败
- `2`：CLI 参数或文件读写用法错误
- `3`：配置、Schema、契约或数据集校验不合法
- `130`：用户 `Ctrl-C` 中断
