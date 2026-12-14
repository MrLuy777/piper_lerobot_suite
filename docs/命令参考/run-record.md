# `piper-suite data record`（`scripts/run/record.sh`）

单 CAN 只读采集标准 3 路数据集，同步将质量遥测写入 `meta/piper_quality.json`。

## 用法

```bash
piper-suite data record \
  --task <任务短名> \
  --layout-id <布局标识> \
  --goal-region <left|center|right> \
  [--episodes N] [--episode-seconds S] [--fps N] [--preview] [--dry-run]
```

- 本机硬件、默认 `fps` / `episodes` / `episode_seconds` 与 `captures_dir` 读取自 `configs/machine.toml`；
- 如需每集指定不同区域，改用 `--goal-sequence left,center,right`（长度须等于 `--episodes`）；
- 加 `--dry-run` 只打印计划 JSON 不写文件、不开硬件。

## 退出码

- `0`：全部集保存成功
- `3`：保存集数不足或参数不合法
- `1`：硬件打开或采集通信异常
