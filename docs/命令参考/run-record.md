# `piper-suite data record`（`scripts/run/record.sh`）

基于 LeRobot 原生 `record_loop` 的配置驱动遥操采集：`PiperLeader`（`Teleoperator`，读主臂控制帧）+ 被动跟随的 `PiperFollower`（`Robot`，不向 CAN 写任何帧，主从由硬件联动）。产出标准 3 路数据集，自动留存输入 YAML 快照 `meta/record_config.yaml`，并将质量遥测写入 `meta/piper_quality.json`。

## 用法

```bash
cp configs/experiments/record_example.yaml configs/experiments/record.local.yaml
piper-suite data record --config configs/experiments/record.local.yaml [--machine <machine.toml>] [--dry-run]
```

- `--config`：必填；指定采集实验配置 YAML（如 `configs/experiments/record.local.yaml`）。本命令不再接受零散业务命令行参数，所有采集参数统一写入 YAML：
  - 必填字段：`mode: record`、`task`、`layout_id`、`goal_region`（`left | center | right`）或 `goal_sequence`（与 `episodes` 等长）、`episodes`、`episode_seconds`、`fps`；
  - `data_task_name`：仅用于暂存/归档磁盘目录与 `repo_id` 的任务短名（只允许字母、数字、下划线、点与连字符；`task` 本身合规时可省略）；
  - 可选字段：`reset_seconds`（默认 `0.0`）、`confirm_episodes`（默认 `true`）、`display_data`（`auto | true | false`，默认 `auto`）、`preview`（默认 `false`）、`captures_dir`、`root`、`repo_id`；
- `--machine`：可选，指定本机硬件配置；未传时自动按当前目录与仓库根目录查找 `configs/machine.toml`（不再静默使用硬编码默认设备，找不到直接报错）；
- 流程：采集前确认（`n` 开始 / `q` 停止，期间 Rerun 持续推流）→ 录制（`n` 结束 / `r` 重录 / `q` 停止）→ 采完确认（`s` 采用保存 / `r` 丢弃重录 / `q` 放弃并停止）；在 YAML 中设 `confirm_episodes: false` 或 `reset_seconds > 0` 可切换自动/定时复位节奏；
- 在 X11 桌面下由 `pynput` 全局监听按键，焦点留在 Rerun 窗口即可直接按键，无需切回终端；
- 实时可视化：YAML `display_data: auto` 时检测到显示器默认弹出 LeRobot 原生 Rerun 窗口（设 `false` 关闭、`true` 强制开启）；备选 OpenCV 拼帧窗口默认关闭（YAML 设 `preview: true` 开启）；
- 加 `--dry-run` 只打印计划 JSON 不写文件、不开硬件。

## 退出码

- `0`：全部集保存成功
- `2`：参数错误、未找到 `configs/machine.toml` 或配置文件不可读
- `3`：保存集数不足或 YAML 配置不合法
- `1`：硬件打开或采集通信异常
