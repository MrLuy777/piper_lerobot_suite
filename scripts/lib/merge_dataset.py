"""把多个本仓 LeRobot 数据集合并成一个，并重建 `piper_*` 注解。

docs: docs/命令参考/run-merge.md

用法：
    merge_dataset.py --out <输出根> [--repo-id <id>] [--plan] <源根> <源根> [...]

为什么不能只调上游：`lerobot.datasets.aggregate_datasets` 只搬 LeRobot 标准元数据，
`meta/piper_episodes.jsonl` 与 `meta/piper_collection.json` 不会进合并结果；而
`piper-check` 只在注解文件存在时校验条数，结果是「无标注但校验通过」。这里按源顺序
和集数偏移重建注解，并写 `merge_info.json` 记录来源与索引映射。

输出先写同级的隐藏 partial 目录，全部校验通过后再原子改名为目标目录；失败不留半成品。
退出码：0 成功；1 运行期失败；2 用法错误；3 输入或元数据不合法。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


class InvalidInput(Exception):
    """源数据/参数不满足合并前置条件（退出码 3）。"""


class MergeFailed(Exception):
    """上游合并或结果校验失败（退出码 1）。"""


@dataclass
class Source:
    """一个已通过前置检查的源数据集。"""

    root: Path
    info: dict
    spec: dict
    annotations: list[dict]

    @property
    def episodes(self) -> int:
        return int(self.info["total_episodes"])

    @property
    def frames(self) -> int:
        return int(self.info["total_frames"])

    @property
    def task(self) -> str:
        return str(self.spec.get("task") or "")

    @property
    def layout_id(self) -> str:
        return str(self.spec.get("layout_id") or "")


def _read_json(path: Path) -> dict:
    if not path.is_file():
        raise InvalidInput(f"缺少 {path.name}：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InvalidInput(f"无法读取 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise InvalidInput(f"{path} 顶层必须是对象")
    return data


def _read_annotations(root: Path, episodes: int) -> list[dict]:
    path = root / "meta" / "piper_episodes.jsonl"
    if not path.is_file():
        raise InvalidInput(f"缺少 {path}（没有采集注解，无法重建合并后的标注）")
    rows: list[dict] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise InvalidInput(f"{path} 第 {number} 行不是合法 JSON：{exc}") from exc
        if not isinstance(row, dict):
            raise InvalidInput(f"{path} 第 {number} 行必须是对象")
        rows.append(row)

    indexes = []
    for row in rows:
        index = row.get("episode_index")
        if not isinstance(index, int) or isinstance(index, bool):
            raise InvalidInput(f"{path} 存在非法 episode_index：{index!r}")
        for key in ("task", "layout_id", "goal_region"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise InvalidInput(f"{path} 的 episode {index} 缺少 {key}")
        indexes.append(index)

    if len(indexes) != len(set(indexes)):
        raise InvalidInput(f"{path} 的 episode_index 有重复")
    if sorted(indexes) != list(range(episodes)):
        missing = sorted(set(range(episodes)) - set(indexes))
        extra = sorted(set(indexes) - set(range(episodes)))
        raise InvalidInput(
            f"{path} 的 episode_index 与 info.json 不一致："
            f"应有 0..{episodes - 1}，缺失 {missing}，越界 {extra}"
        )
    return sorted(rows, key=lambda row: int(row["episode_index"]))


def _load_source(root: Path) -> Source:
    if not root.is_dir():
        raise InvalidInput(f"源根不存在或不是目录：{root}")
    info = _read_json(root / "meta" / "info.json")
    spec = _read_json(root / "meta" / "piper_collection.json")

    for key in ("total_episodes", "total_frames", "fps"):
        value = info.get(key)
        if not isinstance(value, int) or isinstance(value, bool):
            raise InvalidInput(f"{root}/meta/info.json 的 {key} 不是整数：{value!r}")
    if info["total_episodes"] <= 0:
        raise InvalidInput(f"{root}/meta/info.json 的 total_episodes 必须大于 0")
    if info["total_frames"] < 0:
        raise InvalidInput(f"{root}/meta/info.json 的 total_frames 不能为负")
    if not isinstance(info.get("features"), dict) or not info["features"]:
        raise InvalidInput(f"{root}/meta/info.json 缺少 features")
    if not str(info.get("codebase_version") or "").strip():
        raise InvalidInput(f"{root}/meta/info.json 缺少 codebase_version")

    for key in ("task", "layout_id"):
        if not isinstance(spec.get(key), str) or not spec[key].strip():
            raise InvalidInput(f"{root}/meta/piper_collection.json 缺少 {key}")

    annotations = _read_annotations(root, info["total_episodes"])
    return Source(root=root, info=info, spec=spec, annotations=annotations)


def _feature_diff(first: dict, other: dict) -> str:
    """逐 key 说明 features 差在哪，而不是只报「不一致」。"""
    problems: list[str] = []
    for key in sorted(set(first) | set(other)):
        before, after = first.get(key), other.get(key)
        if before == after:
            continue
        if before is None:
            problems.append(f"{key} 只在后者有")
        elif after is None:
            problems.append(f"{key} 只在前者（源 1）有")
        else:
            detail = [
                f"{field}={before.get(field)!r} vs {after.get(field)!r}"
                for field in ("dtype", "shape", "names")
                if before.get(field) != after.get(field)
            ]
            problems.append(f"{key}（{'，'.join(detail)}）" if detail else f"{key} 内容不同")
    return "；".join(problems) or "未知差异"


def _check_compatible(sources: list[Source]) -> None:
    """fps / robot_type / features / schema 必须完全一致（上游也会查，这里先说清是哪一份）。"""
    first = sources[0]
    for position, source in enumerate(sources[1:], start=2):
        label = f"源 {position}（{source.root}）"
        for key in ("codebase_version", "fps", "robot_type"):
            if source.info.get(key) != first.info.get(key):
                raise InvalidInput(
                    f"{label} 与源 1 的 {key} 不一致："
                    f"{source.info.get(key)!r} vs {first.info.get(key)!r}"
                )
        if source.info["features"] != first.info["features"]:
            raise InvalidInput(
                f"{label} 与源 1 的 features 不一致："
                f"{_feature_diff(first.info['features'], source.info['features'])}"
            )
        # 采集规范里的语义字段：维度顺序/单位不同就不能混在同一个训练集里。
        for key in ("state", "action"):
            if source.spec.get(key) != first.spec.get(key):
                raise InvalidInput(f"{label} 与源 1 的 piper_collection.json {key} 定义不一致")


def _check_output(root: Path, sources: list[Source]) -> None:
    if root.exists() or root.is_symlink():
        raise InvalidInput(f"输出已存在，拒绝覆盖：{root}")
    if not root.parent.is_dir():
        raise InvalidInput(f"输出父目录不存在：{root.parent}")
    for source in sources:
        if root == source.root:
            raise InvalidInput(f"输出不能等于源根：{root}")
        if root.is_relative_to(source.root):
            raise InvalidInput(f"输出不能放在源根里面：{root} 在 {source.root} 下")
        if source.root.is_relative_to(root):
            raise InvalidInput(f"源根不能放在输出里面：{source.root} 在 {root} 下")
    if len({source.root for source in sources}) != len(sources):
        raise InvalidInput("同一个源根出现了多次")


def _dir_bytes(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except OSError:
            continue
    return total


def _check_disk(root: Path, need: int) -> None:
    free = shutil.disk_usage(root).free
    if free < need:
        raise InvalidInput(
            f"输出父目录剩余空间不足：需要约 {_human(need)}，可用 {_human(free)}（{root}）"
        )


def _human(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GiB"


def _build_annotations(sources: list[Source]) -> list[dict]:
    """按源顺序拼接，episode_index 加上累计偏移；保留原 task/goal_region/layout_id。"""
    rows: list[dict] = []
    offset = 0
    for source in sources:
        for row in source.annotations:
            old = int(row["episode_index"])
            item = dict(row)
            item["episode_index"] = offset + old
            item["source_root"] = str(source.root)
            item["source_episode_index"] = old
            rows.append(item)
        offset += source.episodes
    return rows


def _build_spec(sources: list[Source], root: Path, repo_id: str, annotations: list[dict]) -> dict:
    first = sources[0].spec
    tasks = {row["task"] for row in annotations}
    layouts = {row["layout_id"] for row in annotations}
    # 硬件/时序字段沿用源 1；逐源差异都记在 merge_info.json 里。
    spec = {
        key: value
        for key, value in first.items()
        if key not in {"root", "repo_id", "episodes", "goal_sequence", "task", "layout_id"}
    }
    spec.update(
        {
            "root": str(root),
            "repo_id": repo_id,
            "episodes": len(annotations),
            "goal_sequence": [row["goal_region"] for row in annotations],
            "task": tasks.pop() if len(tasks) == 1 else "mixed",
            "layout_id": layouts.pop() if len(layouts) == 1 else "mixed",
            "merged": True,
            "source_roots": [str(source.root) for source in sources],
        }
    )
    return spec


def _build_merge_info(sources: list[Source], root: Path, repo_id: str) -> dict:
    offset = 0
    rows = []
    for source in sources:
        rows.append(
            {
                "root": str(source.root),
                "repo_id": source.spec.get("repo_id", ""),
                "task": source.task,
                "layout_id": source.layout_id,
                "episodes": source.episodes,
                "frames": source.frames,
                "episode_index_offset": offset,
                "episode_index_range": [offset, offset + source.episodes - 1],
                "collection": source.spec,
            }
        )
        offset += source.episodes
    try:
        lerobot_version = version("lerobot")
    except PackageNotFoundError:
        lerobot_version = "unknown"
    return {
        "tool": "scripts/lib/merge_dataset.py",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "lerobot_version": lerobot_version,
        "output": str(root),
        "repo_id": repo_id,
        "fps": sources[0].info.get("fps"),
        "robot_type": sources[0].info.get("robot_type"),
        "codebase_version": sources[0].info.get("codebase_version"),
        "total_episodes": sum(source.episodes for source in sources),
        "total_frames": sum(source.frames for source in sources),
        "sources": rows,
        "annotation_policy": "piper_episodes.jsonl 由本脚本按源顺序重建，episode_index 连续",
    }


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _aggregate(sources: list[Source], partial: Path, repo_id: str) -> None:
    """调用上游合并；repo_id 只用于本地元数据，root 由调用方指定。"""
    try:
        from lerobot.datasets.dataset_tools import aggregate_datasets
    except Exception as exc:  # 上游 import 失败类型不稳定
        raise MergeFailed(f"无法导入 lerobot：{exc}") from exc

    aggregate_datasets(
        repo_ids=[f"local/merge_src_{index:02d}" for index in range(len(sources))],
        aggr_repo_id=repo_id,
        roots=[source.root for source in sources],
        aggr_root=partial,
    )


def _verify(partial: Path, sources: list[Source], annotations: list[dict]) -> None:
    """改名前的最后一道闸门：集数/帧数/列/标注数任何一项不符都不落盘。"""
    info = _read_json(partial / "meta" / "info.json")
    expected_episodes = sum(source.episodes for source in sources)
    expected_frames = sum(source.frames for source in sources)
    if info.get("total_episodes") != expected_episodes:
        raise MergeFailed(
            f"合并结果集数不符：{info.get('total_episodes')} != {expected_episodes}"
        )
    if info.get("total_frames") != expected_frames:
        raise MergeFailed(f"合并结果帧数不符：{info.get('total_frames')} != {expected_frames}")

    try:
        from piper_collect.check import inspect_dataset
    except Exception as exc:
        raise MergeFailed(f"无法导入 piper_collect.check：{exc}") from exc
    report = inspect_dataset(partial)
    if report["issues"]:
        raise MergeFailed("合并结果未通过 piper-check：" + "；".join(report["issues"]))
    if report["episodes"] != expected_episodes or report["frames"] != expected_frames:
        raise MergeFailed(
            f"合并结果与数据文件不一致：{report['episodes']} 集 / {report['frames']} 帧，"
            f"应为 {expected_episodes} 集 / {expected_frames} 帧"
        )

    written = sum(
        1 for line in (partial / "meta" / "piper_episodes.jsonl").read_text(encoding="utf-8").splitlines() if line
    )
    if written != len(annotations):
        raise MergeFailed(f"合并后注解条数不符：{written} != {len(annotations)}")


def _repo_id_for(root: Path) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", root.name).strip("_") or "merged"
    return f"local/merged_{cleaned}"


def _print_plan(sources: list[Source], root: Path, repo_id: str) -> None:
    total_episodes = sum(source.episodes for source in sources)
    total_frames = sum(source.frames for source in sources)
    print("[合并计划]")
    print(f"  输出: {root}")
    print(f"  repo_id: {repo_id}")
    print(f"  源: {len(sources)} 个")
    for source in sources:
        print(
            f"    - {source.root}  {source.episodes} 集 / {source.frames} 帧"
            f"  task={source.task}  layout={source.layout_id}"
        )
    print(f"  合计: {total_episodes} 集 / {total_frames} 帧")
    print(
        f"  schema: {sources[0].info.get('codebase_version')}"
        f"  fps: {sources[0].info.get('fps')}"
        f"  robot_type: {sources[0].info.get('robot_type')}"
    )
    print(f"  输出父目录可用空间: {_human(shutil.disk_usage(root.parent).free)}")
    print()
    print(f"MERGE_OUT={root}")
    print(f"MERGE_REPO_ID={repo_id}")
    print(f"MERGE_SOURCES={len(sources)}")
    print(f"MERGE_EPISODES={total_episodes}")
    print(f"MERGE_FRAMES={total_frames}")
    print(f"MERGE_FPS={sources[0].info.get('fps')}")
    print(f"MERGE_SCHEMA={sources[0].info.get('codebase_version')}")


def merge(sources: list[Source], root: Path, repo_id: str, plan: bool) -> None:
    """校验 →（plan 则打印）→ 合并到 partial → 重建注解 → 校验 → 原子改名。"""
    _check_compatible(sources)
    _check_output(root, sources)
    need = sum(_dir_bytes(source.root) for source in sources)
    _check_disk(root.parent, need)

    annotations = _build_annotations(sources)
    if plan:
        _print_plan(sources, root, repo_id)
        return

    partial = root.parent / f".{root.name}.partial-{os.getpid()}"
    if partial.exists() or partial.is_symlink():
        raise MergeFailed(f"临时目录已存在，先清理：{partial}")
    print(f"[合并] {len(sources)} 个源 → {root}", flush=True)
    try:
        _aggregate(sources, partial, repo_id)

        meta = partial / "meta"
        if not meta.is_dir():
            raise MergeFailed(f"合并结果缺少 meta 目录：{meta}")
        (meta / "piper_episodes.jsonl").write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in annotations) + "\n",
            encoding="utf-8",
        )
        _write_json(meta / "piper_collection.json", _build_spec(sources, root, repo_id, annotations))
        _write_json(meta / "merge_info.json", _build_merge_info(sources, root, repo_id))

        _verify(partial, sources, annotations)
        os.rename(partial, root)
    finally:
        if partial.exists():
            shutil.rmtree(partial, ignore_errors=True)

    print(
        f"[合并] 完成：{root}（{sum(s.episodes for s in sources)} 集 / "
        f"{sum(s.frames for s in sources)} 帧）",
        flush=True,
    )
    print(f"MERGE_OUT={root}")
    print(f"MERGE_REPO_ID={repo_id}")
    print(f"MERGE_EPISODES={sum(s.episodes for s in sources)}")
    print(f"MERGE_FRAMES={sum(s.frames for s in sources)}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="合并多个本仓 LeRobot 数据集，并重建 piper_* 注解",
    )
    parser.add_argument("--out", required=True, type=Path, help="输出数据集根（必须不存在）")
    parser.add_argument("--repo-id", default=None, help="输出 repo_id，默认 local/merged_<目录名>")
    parser.add_argument("--plan", action="store_true", help="只校验并打印计划，不写任何文件")
    parser.add_argument("sources", nargs="+", type=Path, help="源数据集根，至少两个，按给定顺序拼接")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if len(args.sources) < 2:
        print("[错误] 至少需要两个源根；单个数据集不需要合并", file=sys.stderr)
        return 2

    try:
        sources = [_load_source(path.expanduser().resolve()) for path in args.sources]
        root = args.out.expanduser().resolve()
        repo_id = args.repo_id or _repo_id_for(root)
        merge(sources, root, repo_id, args.plan)
    except InvalidInput as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 3
    except MergeFailed as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - 上游异常类型不稳定，统一报错退出
        print(f"[错误] 合并失败：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
