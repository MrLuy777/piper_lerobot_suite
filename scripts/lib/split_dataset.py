"""按显式 episode 索引把 LeRobot 数据集切成 train/val 两个子集。

docs: docs/命令参考/run-train-act.md

用法：
    split_dataset.py <数据集根> <val 索引,逗号分隔> <输出父目录>

产物：<输出父目录>/train、<输出父目录>/val。原始数据集只读，不做修改。
为什么不用 lerobot-edit-dataset split：它把结果写到 HF_LEROBOT_HOME，不在本仓数据盘上。
退出码：0 成功；1 运行期失败；2 用法错误；3 索引不合法。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _fail(message: str, code: int) -> int:
    print(message, file=sys.stderr)
    return code


def _episodes(root: Path) -> int:
    info = root / "meta" / "info.json"
    if not info.is_file():
        raise ValueError(f"不是 LeRobot 数据集根（缺 meta/info.json）：{root}")
    data = json.loads(info.read_text(encoding="utf-8"))
    total = int(data.get("total_episodes") or 0)
    if total <= 0:
        raise ValueError(f"meta/info.json 的 total_episodes 无效：{total}")
    return total


def _carry_metadata(src: Path, dst: Path, mapping: dict[int, int]) -> None:
    """把本仓的注解带进子集：split_dataset 只搬 LeRobot 标准元数据，不搬 piper_* 文件。

    mapping 是「源 episode_index → 子集 episode_index」。
    """
    import shutil

    meta = dst / "meta"
    src_jsonl = src / "meta" / "piper_episodes.jsonl"
    if src_jsonl.is_file():
        rows = {}
        for line in src_jsonl.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            rows[int(row["episode_index"])] = row
        out = []
        for old, new in sorted(mapping.items(), key=lambda item: item[1]):
            row = dict(rows.get(old, {}))
            row["episode_index"] = new
            row["source_episode_index"] = old
            out.append(row)
        (meta / "piper_episodes.jsonl").write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in out) + "\n",
            encoding="utf-8",
        )

    src_spec = src / "meta" / "piper_collection.json"
    if src_spec.is_file():
        shutil.copy2(src_spec, meta / "piper_collection.json")

    info = {
        "source_root": str(src),
        "episode_mapping": {str(old): new for old, new in sorted(mapping.items())},
    }
    (meta / "split_info.json").write_text(
        json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        return _fail("用法：split_dataset.py <数据集根> <val 索引,逗号分隔> <输出父目录>", 2)

    root = Path(argv[0]).expanduser()
    out_dir = Path(argv[2]).expanduser()
    try:
        val = sorted({int(item) for item in argv[1].split(",") if item.strip()})
    except ValueError:
        return _fail(f"[错误] val 索引必须是逗号分隔的整数：{argv[1]}", 3)

    try:
        total = _episodes(root)
    except (OSError, ValueError) as exc:
        return _fail(f"[错误] {exc}", 3)

    if not val:
        return _fail("[错误] val 索引为空，不需要切分", 3)
    bad = [index for index in val if index < 0 or index >= total]
    if bad:
        return _fail(f"[错误] val 索引越界 {bad}，有效范围 0..{total - 1}", 3)
    if len(val) >= total:
        return _fail(f"[错误] val 用了 {len(val)} 集，总集数 {total}，训练集为空", 3)

    train = [index for index in range(total) if index not in set(val)]

    try:
        from lerobot.datasets.dataset_tools import split_dataset
        from lerobot.datasets.lerobot_dataset import LeRobotDataset

        dataset = LeRobotDataset("local/split_src", root=root)
        split_dataset(dataset, {"train": train, "val": val}, output_dir=out_dir)
    except Exception as exc:  # noqa: BLE001 - 上游异常类型不稳定，统一报错退出
        return _fail(f"[错误] 切分失败：{exc}", 1)

    try:
        _carry_metadata(root, out_dir / "train", {old: new for new, old in enumerate(train)})
        _carry_metadata(root, out_dir / "val", {old: new for new, old in enumerate(val)})
    except (OSError, ValueError, KeyError) as exc:
        return _fail(f"[错误] 拷贝注解失败：{exc}", 1)

    print(f"SPLIT_TRAIN_ROOT={out_dir / 'train'}")
    print(f"SPLIT_VAL_ROOT={out_dir / 'val'}")
    print(f"SPLIT_TRAIN_EPISODES={len(train)}")
    print(f"SPLIT_VAL_EPISODES={len(val)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
