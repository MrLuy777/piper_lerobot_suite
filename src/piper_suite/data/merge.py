"""Multi-session dataset merging with atomic write and metadata reconstruction."""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from piper_suite.data.collect import DATA_TASK_NAME_RE
from piper_suite.data.validate import validate_dataset
from piper_suite.errors import RuntimeFailure, ValidationError


@dataclass(frozen=True)
class MergeSource:
    """Validated source dataset ready for aggregation."""

    root: Path
    info: dict
    spec: dict
    annotations: list[dict]
    quality: dict | None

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
    def data_task_name(self) -> str:
        return str(self.spec.get("data_task_name") or self.spec.get("task") or "")

    @property
    def layout_id(self) -> str:
        return str(self.spec.get("layout_id") or "")


def _read_json(path: Path) -> dict:
    if not path.is_file():
        raise ValidationError(f"缺少 {path.name}：{path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValidationError(f"无法读取 {path}：{exc}") from exc
    if not isinstance(data, dict):
        raise ValidationError(f"{path} 顶层必须是 JSON 对象")
    return data


def _read_annotations(root: Path, episodes: int) -> list[dict]:
    path = root / "meta" / "piper_episodes.jsonl"
    if not path.is_file():
        raise ValidationError(f"缺少 {path}（没有采集注解，无法重建合并标注）")
    rows: list[dict] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{path} 第 {line_no} 行不是合法 JSON：{exc}") from exc
        if not isinstance(row, dict):
            raise ValidationError(f"{path} 第 {line_no} 行必须是对象")
        rows.append(row)

    indexes = []
    for row in rows:
        idx = row.get("episode_index")
        if not isinstance(idx, int) or isinstance(idx, bool):
            raise ValidationError(f"{path} 存在非法 episode_index：{idx!r}")
        for key in ("task", "layout_id", "goal_region"):
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise ValidationError(f"{path} 的 episode {idx} 缺少 {key}")
        indexes.append(idx)

    if len(indexes) != len(set(indexes)):
        raise ValidationError(f"{path} 的 episode_index 有重复")
    if sorted(indexes) != list(range(episodes)):
        raise ValidationError(f"{path} 的 episode_index 与 info.json 不一致（应为 0..{episodes - 1}）")
    return sorted(rows, key=lambda r: int(r["episode_index"]))


def _load_source(root: Path) -> MergeSource:
    if not root.is_dir():
        raise ValidationError(f"源数据集根不存在：{root}")
    report = validate_dataset(root)
    if not report.ok:
        raise ValidationError(f"源数据集未通过校验（{root}）：" + "；".join(report.issues))

    info = _read_json(root / "meta" / "info.json")
    spec = _read_json(root / "meta" / "piper_collection.json")
    annotations = _read_annotations(root, int(info["total_episodes"]))
    quality_path = root / "meta" / "piper_quality.json"
    quality = _read_json(quality_path) if quality_path.is_file() else None
    return MergeSource(root=root, info=info, spec=spec, annotations=annotations, quality=quality)


def _check_compatible(sources: list[MergeSource]) -> None:
    first = sources[0]
    for pos, src in enumerate(sources[1:], start=2):
        label = f"源 {pos}（{src.root}）"
        for key in ("codebase_version", "fps", "robot_type"):
            if src.info.get(key) != first.info.get(key):
                raise ValidationError(
                    f"{label} 与源 1 的 {key} 不一致：{src.info.get(key)!r} vs {first.info.get(key)!r}"
                )
        if src.info.get("features") != first.info.get("features"):
            raise ValidationError(f"{label} 与源 1 的 features 不一致")
        for key in ("state", "action"):
            if src.spec.get(key) != first.spec.get(key):
                raise ValidationError(f"{label} 与源 1 的 piper_collection.json {key} 定义不一致")


def _check_output(out_root: Path, sources: list[MergeSource]) -> None:
    if out_root.exists() or out_root.is_symlink():
        raise ValidationError(f"输出目录已存在，拒绝覆盖：{out_root}")
    if not out_root.parent.is_dir():
        raise ValidationError(f"输出父目录不存在：{out_root.parent}")
    for src in sources:
        if out_root == src.root or out_root.is_relative_to(src.root) or src.root.is_relative_to(out_root):
            raise ValidationError(f"输出目录不能与源目录重叠：{out_root} vs {src.root}")
    if len({src.root for src in sources}) != len(sources):
        raise ValidationError("同一个源目录出现了多次")


def _build_annotations(sources: list[MergeSource]) -> list[dict]:
    rows: list[dict] = []
    offset = 0
    for src in sources:
        for row in src.annotations:
            old_idx = int(row["episode_index"])
            item = dict(row)
            item["episode_index"] = offset + old_idx
            item["source_root"] = str(src.root)
            item["source_episode_index"] = old_idx
            if "data_task_name" not in item and src.data_task_name:
                item["data_task_name"] = src.data_task_name
            rows.append(item)
        offset += src.episodes
    return rows


def _build_merged_quality(sources: list[MergeSource]) -> dict | None:
    if not all(src.quality is not None for src in sources):
        return None
    episodes: list[dict] = []
    offset = 0
    for src in sources:
        assert src.quality is not None
        for row in src.quality.get("episodes", []):
            item = dict(row)
            item["episode_index"] = offset + int(row["episode_index"])
            episodes.append(item)
        offset += src.episodes
    return {
        "total_episodes": sum(src.episodes for src in sources),
        "total_frames": sum(src.frames for src in sources),
        "max_state_age_s": max(float(src.quality.get("max_state_age_s", 0.0)) for src in sources if src.quality),
        "max_camera_age_s": max(float(src.quality.get("max_camera_age_s", 0.0)) for src in sources if src.quality),
        "max_camera_skew_s": max(float(src.quality.get("max_camera_skew_s", 0.0)) for src in sources if src.quality),
        "min_state_hz": min(float(src.quality.get("min_state_hz", 0.0)) for src in sources if src.quality),
        "max_action_hz": max(float(src.quality.get("max_action_hz", 0.0)) for src in sources if src.quality),
        "episodes": episodes,
    }


def _repo_id_for(root: Path) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", root.name).strip("_") or "merged"
    return f"local/merged_{cleaned}"


def expand_source_paths(patterns: Sequence[Path | str]) -> list[Path]:
    """Expand explicit paths and glob wildcards into ordered, deduplicated dataset roots."""
    expanded: list[Path] = []
    seen: set[Path] = set()
    for raw in patterns:
        raw_str = os.path.expanduser(str(raw))
        if any(ch in raw_str for ch in "*?["):
            matches = sorted(Path(p).resolve() for p in glob.glob(raw_str) if Path(p).is_dir())
            if not matches:
                raise ValidationError(f"通配符未匹配到任何数据集目录：{raw}")
        else:
            matches = [Path(raw_str).resolve()]
        for path in matches:
            if path not in seen:
                seen.add(path)
                expanded.append(path)
    return expanded


def merge_datasets(
    source_roots: Sequence[Path | str],
    out_root: Path | str,
    *,
    repo_id: str | None = None,
    data_task_name: str | None = None,
    plan_only: bool = False,
) -> dict:
    """Merge >= 2 validated Piper datasets atomically and rebuild annotations."""
    resolved_sources = expand_source_paths(source_roots)
    if len(resolved_sources) < 2:
        raise ValidationError("至少需要两个源数据集目录；单个数据集不需要合并")

    if data_task_name is not None:
        cleaned_name = str(data_task_name).strip()
        if not cleaned_name or not DATA_TASK_NAME_RE.match(cleaned_name):
            raise ValidationError(
                f"data_task_name 只允许字母、数字、下划线、点与连字符：{data_task_name!r}"
            )
    else:
        cleaned_name = None

    resolved_out = Path(out_root).expanduser().resolve()
    sources = [_load_source(p) for p in resolved_sources]
    _check_compatible(sources)
    _check_output(resolved_out, sources)

    total_episodes = sum(src.episodes for src in sources)
    total_frames = sum(src.frames for src in sources)
    resolved_repo_id = repo_id or _repo_id_for(resolved_out)
    annotations = _build_annotations(sources)
    unique_tasks = sorted({row["task"] for row in annotations})
    src_data_task_names = {src.data_task_name for src in sources if src.data_task_name}
    resolved_data_task_name = cleaned_name or (
        next(iter(src_data_task_names)) if len(src_data_task_names) == 1 else "mixed"
    )

    if plan_only:
        return {
            "output": str(resolved_out),
            "repo_id": resolved_repo_id,
            "sources": [str(src.root) for src in sources],
            "total_episodes": total_episodes,
            "total_frames": total_frames,
            "tasks": unique_tasks,
            "data_task_name": resolved_data_task_name,
            "fps": sources[0].info.get("fps"),
            "schema": sources[0].info.get("codebase_version"),
        }

    from lerobot.datasets.aggregate import aggregate_datasets

    partial = resolved_out.parent / f".{resolved_out.name}.partial-{os.getpid()}"
    if partial.exists() or partial.is_symlink():
        raise RuntimeFailure(f"临时目录已存在，请先清理：{partial}")

    try:
        aggregate_datasets(
            repo_ids=[f"local/merge_src_{idx:02d}" for idx in range(len(sources))],
            aggr_repo_id=resolved_repo_id,
            roots=[src.root for src in sources],
            aggr_root=partial,
        )

        meta_dir = partial / "meta"
        if not meta_dir.is_dir():
            raise RuntimeFailure(f"合并结果缺少 meta 目录：{meta_dir}")

        (meta_dir / "piper_episodes.jsonl").write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in annotations) + "\n",
            encoding="utf-8",
        )

        first_spec = sources[0].spec
        tasks = {row["task"] for row in annotations}
        layouts = {row["layout_id"] for row in annotations}
        merged_spec = {
            k: v
            for k, v in first_spec.items()
            if k not in {"root", "repo_id", "episodes", "goal_sequence", "task", "data_task_name", "layout_id"}
        }
        merged_spec.update(
            {
                "root": str(resolved_out),
                "repo_id": resolved_repo_id,
                "episodes": len(annotations),
                "goal_sequence": [row["goal_region"] for row in annotations],
                "task": next(iter(tasks)) if len(tasks) == 1 else "mixed",
                "data_task_name": resolved_data_task_name,
                "layout_id": next(iter(layouts)) if len(layouts) == 1 else "mixed",
                "merged": True,
                "source_roots": [str(src.root) for src in sources],
            }
        )
        (meta_dir / "piper_collection.json").write_text(
            json.dumps(merged_spec, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        try:
            lerobot_ver = version("lerobot")
        except PackageNotFoundError:
            lerobot_ver = "unknown"
        merge_info = {
            "tool": "piper_suite.data.merge",
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "lerobot_version": lerobot_ver,
            "output": str(resolved_out),
            "repo_id": resolved_repo_id,
            "data_task_name": resolved_data_task_name,
            "tasks": unique_tasks,
            "total_episodes": total_episodes,
            "total_frames": total_frames,
            "sources": [
                {
                    "root": str(src.root),
                    "episodes": src.episodes,
                    "frames": src.frames,
                    "task": src.task,
                    "data_task_name": src.data_task_name,
                    "layout_id": src.layout_id,
                }
                for src in sources
            ],
        }
        (meta_dir / "merge_info.json").write_text(
            json.dumps(merge_info, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        merged_quality = _build_merged_quality(sources)
        if merged_quality is not None:
            (meta_dir / "piper_quality.json").write_text(
                json.dumps(merged_quality, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

        # P3-1 fix: validate merged directory directly via Python API (no relative shell path).
        report = validate_dataset(partial, expect_episodes=total_episodes)
        if not report.ok:
            raise RuntimeFailure("合并后数据集校验未通过：" + "；".join(report.issues))
        if report.frames != total_frames:
            raise RuntimeFailure(f"合并后帧数不符：{report.frames} != {total_frames}")

        os.rename(partial, resolved_out)
    finally:
        if partial.exists():
            shutil.rmtree(partial, ignore_errors=True)

    return {
        "output": str(resolved_out),
        "repo_id": resolved_repo_id,
        "data_task_name": resolved_data_task_name,
        "tasks": unique_tasks,
        "total_episodes": total_episodes,
        "total_frames": total_frames,
    }
