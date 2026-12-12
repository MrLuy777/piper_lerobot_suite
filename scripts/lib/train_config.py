"""训练配置：校验 `_run` 段，输出 shell 变量或净化后的 lerobot 配置。

docs: docs/命令参考/run-train-act.md

用法：
    train_config.py run <config.yaml>
    train_config.py render <config.yaml> <输出 yaml> <output_dir>

`holdout_episodes` 是要**排除**出训练的 episode 索引；训练集是它的补集，由本脚本算，
不接受手写。索引相对源数据集（0-based，见 meta/info.json 的 total_episodes），
render 直接写进 `dataset.episodes`，不再切分数据集。

`_run` 是本仓字段，draccus 不认识，render 会把它剥掉再交给 lerobot。
退出码：0 成功；2 用法或读文件失败；3 字段不合法。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

RUN_KEYS = {
    "mode",
    "dataset_root",
    "task_name",
    "output_parent",
    "steps",
    "batch_size",
    "holdout_episodes",
}
MODES = {"train", "train+eval"}
# 步数缺省口径：约 15–20 epoch（batch 8、200 帧/集）；640×480 的实际吞吐另算
STEPS_PER_EPISODE = 300
TASK_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _fail(message: str, code: int = 3) -> int:
    print(message, file=sys.stderr)
    return code


def _load(path: Path) -> tuple[dict, dict]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"读取失败：{exc}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"YAML 语法错误：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} 顶层必须是映射")
    run = data.get("_run")
    if not isinstance(run, dict):
        raise ValueError(f"{path} 缺少 _run: 段")
    unknown = sorted(set(run) - RUN_KEYS)
    if unknown:
        raise ValueError(f"_run 有未知字段 {unknown}，只接受 {sorted(RUN_KEYS)}")
    return data, run


def _dataset_meta(root: Path) -> tuple[int, int, str]:
    info = root / "meta" / "info.json"
    if not info.is_file():
        raise ValueError(f"不是 LeRobot 数据集根（缺 meta/info.json）：{root}")
    try:
        data = json.loads(info.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"meta/info.json 不是合法 JSON：{exc}") from exc
    episodes = int(data.get("total_episodes") or 0)
    frames = int(data.get("total_frames") or 0)
    if episodes <= 0:
        raise ValueError(f"meta/info.json 的 total_episodes 无效：{episodes}")
    return episodes, frames, str(data.get("codebase_version") or "")


def _positive_int(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{label} 必须是正整数，当前为 {value!r}")
    return value


def _resolve(run: dict) -> dict:
    mode = str(run.get("mode") or "train").strip()
    if mode not in MODES:
        raise ValueError(f"_run.mode 只能是 {sorted(MODES)}，当前为 {mode!r}")

    raw_root = run.get("dataset_root")
    if not raw_root:
        raise ValueError("_run.dataset_root 不能为空")
    root = Path(str(raw_root)).expanduser()
    if not root.is_absolute():
        raise ValueError(f"_run.dataset_root 必须是绝对路径：{root}")
    episodes, frames, version = _dataset_meta(root)

    task = str(run.get("task_name") or "").strip()
    if not task:
        raise ValueError("_run.task_name 不能为空")
    if not TASK_RE.match(task):
        raise ValueError(f"_run.task_name 只允许字母、数字、下划线和连字符：{task}")

    raw_parent = str(run.get("output_parent") or "").strip()
    if not raw_parent:
        raise ValueError("_run.output_parent 不能为空")
    parent = Path(raw_parent).expanduser()
    if not parent.is_absolute():
        raise ValueError(f"_run.output_parent 必须是绝对路径：{parent}")

    batch_size = _positive_int(run.get("batch_size", 8), "_run.batch_size")

    raw_holdout = run.get("holdout_episodes") or []
    if not isinstance(raw_holdout, list):
        raise ValueError(f"_run.holdout_episodes 必须是整数列表，当前为 {raw_holdout!r}")
    for index in raw_holdout:
        if not isinstance(index, int) or isinstance(index, bool):
            raise ValueError(f"_run.holdout_episodes 必须是整数列表，当前含 {index!r}")
    holdout = sorted(set(raw_holdout))
    if len(holdout) != len(raw_holdout):
        raise ValueError(f"_run.holdout_episodes 有重复索引：{raw_holdout}")
    bad = [index for index in holdout if index < 0 or index >= episodes]
    if bad:
        raise ValueError(f"holdout 索引越界 {bad}，有效范围 0..{episodes - 1}")
    if len(holdout) >= episodes:
        raise ValueError(f"holdout 用了 {len(holdout)} 集，总集数 {episodes}，训练集为空")

    held = set(holdout)
    train = [index for index in range(episodes) if index not in held]

    raw_steps = run.get("steps")
    if raw_steps in (None, ""):
        steps = len(train) * STEPS_PER_EPISODE
    else:
        steps = _positive_int(raw_steps, "_run.steps")

    return {
        "mode": mode,
        "root": root,
        "episodes": episodes,
        "frames": frames,
        "version": version,
        "task": task,
        "parent": parent,
        "steps": steps,
        "batch_size": batch_size,
        "holdout": holdout,
        "train": train,
    }


def cmd_run(path: Path) -> int:
    _, run = _load(path)
    values = _resolve(run)
    print(f"RUN_MODE={values['mode']}")
    print(f"RUN_DATASET_ROOT={values['root']}")
    print(f"RUN_TASK_NAME={values['task']}")
    print(f"RUN_OUTPUT_PARENT={values['parent']}")
    print(f"RUN_STEPS={values['steps']}")
    print(f"RUN_BATCH_SIZE={values['batch_size']}")
    print(f"RUN_HOLDOUT_EPISODES={','.join(str(index) for index in values['holdout'])}")
    print(f"RUN_TRAIN_EPISODES={','.join(str(index) for index in values['train'])}")
    print(f"RUN_TRAIN_COUNT={len(values['train'])}")
    print(f"RUN_EPISODES={values['episodes']}")
    print(f"RUN_FRAMES={values['frames']}")
    print(f"RUN_SCHEMA={values['version']}")
    return 0


def cmd_render(path: Path, out_path: Path, output_dir: str) -> int:
    data, run = _load(path)
    values = _resolve(run)

    data.pop("_run", None)
    dataset = data.get("dataset")
    if not isinstance(dataset, dict):
        dataset = {}
    # root 指本地目录，repo_id 只是标签/缓存键，但 DatasetConfig 要求必填
    dataset["repo_id"] = f"local/{values['task']}"
    dataset["root"] = str(values["root"])
    # 显式列出训练集：留出集不进训练，事后从 resolved_config 就能看出训了哪几集
    dataset["episodes"] = values["train"]
    data["dataset"] = dataset
    data["output_dir"] = str(Path(output_dir))
    data["steps"] = values["steps"]
    data["batch_size"] = values["batch_size"]
    policy = data.get("policy")
    if not isinstance(policy, dict):
        policy = {}
    policy["repo_id"] = f"local/{values['task']}"
    data["policy"] = policy

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        "# 由 run/train_act.sh 生成，勿手改：这是传给 lerobot 的最终配置。\n"
        + yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        return _fail(
            "用法：train_config.py run <config.yaml> | render <config.yaml> <out> <output_dir>", 2
        )
    command, *rest = argv

    try:
        if command == "run":
            if len(rest) != 1:
                return _fail("用法：train_config.py run <config.yaml>", 2)
            return cmd_run(Path(rest[0]))
        if command == "render":
            if len(rest) != 3:
                return _fail(
                    "用法：train_config.py render <config.yaml> <输出 yaml> <output_dir>",
                    2,
                )
            return cmd_render(Path(rest[0]), Path(rest[1]), rest[2])
    except ValueError as exc:
        return _fail(f"[错误] {exc}", 3)
    except OSError as exc:
        return _fail(f"[错误] {exc}", 2)

    return _fail(f"未知子命令：{command}", 2)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
