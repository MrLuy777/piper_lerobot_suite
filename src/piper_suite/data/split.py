"""Stratified train/holdout episode splitting by index, layout_id, or goal_region."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from piper_suite.errors import ValidationError


@dataclass(frozen=True)
class SplitResult:
    """Resolved 0-based episode split indices."""

    total_episodes: int
    train_episodes: tuple[int, ...]
    holdout_episodes: tuple[int, ...]
    holdout_by_rule: dict[str, list[int]]


def load_episode_annotations(root: Path | str) -> list[dict]:
    """Load ``meta/piper_episodes.jsonl`` ordered by ``episode_index``."""
    path = Path(root) / "meta" / "piper_episodes.jsonl"
    if not path.is_file():
        raise ValidationError(f"缺少 {path}，无法按 layout_id / goal_region 切分")
    rows: list[dict] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{path} 第 {line_no} 行不是合法 JSON：{exc}") from exc
        if not isinstance(row, dict):
            raise ValidationError(f"{path} 第 {line_no} 行必须是 JSON 对象")
        rows.append(row)
    return sorted(rows, key=lambda r: int(r["episode_index"]))


def _total_episodes(root: Path) -> int:
    info_path = root / "meta" / "info.json"
    if not info_path.is_file():
        raise ValidationError(f"缺少 meta/info.json：{info_path}")
    info = json.loads(info_path.read_text(encoding="utf-8"))
    total = int(info.get("total_episodes") or 0)
    if total <= 0:
        raise ValidationError(f"meta/info.json 的 total_episodes 无效：{total}")
    return total


def compute_split(
    root: Path | str,
    *,
    holdout_episodes: Sequence[int] = (),
    holdout_layout_ids: Sequence[str] = (),
    holdout_goal_regions: Sequence[str] = (),
) -> SplitResult:
    """Compute train/holdout episode indices from explicit indices and/or metadata rules."""
    root_path = Path(root)
    total = _total_episodes(root_path)

    explicit: list[int] = []
    for idx in holdout_episodes:
        if idx < 0 or idx >= total:
            raise ValidationError(f"holdout_episodes 越界（共 {total} 集）：{idx}")
        explicit.append(int(idx))

    holdout_set = set(explicit)
    by_rule: dict[str, list[int]] = {"explicit": sorted(set(explicit))}

    if holdout_layout_ids or holdout_goal_regions:
        annotations = load_episode_annotations(root_path)
        wanted_layouts = {item.strip() for item in holdout_layout_ids if item.strip()}
        wanted_regions = {item.strip() for item in holdout_goal_regions if item.strip()}

        matched_layouts: set[str] = set()
        matched_regions: set[str] = set()
        rule_indices: list[int] = []

        for row in annotations:
            ep = int(row["episode_index"])
            layout = str(row.get("layout_id") or "")
            region = str(row.get("goal_region") or "")
            hit = False
            if layout in wanted_layouts:
                matched_layouts.add(layout)
                hit = True
            if region in wanted_regions:
                matched_regions.add(region)
                hit = True
            if hit:
                rule_indices.append(ep)
                holdout_set.add(ep)

        missing_layouts = sorted(wanted_layouts - matched_layouts)
        if missing_layouts:
            raise ValidationError(f"holdout_layout_ids 在数据集中未匹配到任何集：{missing_layouts}")
        missing_regions = sorted(wanted_regions - matched_regions)
        if missing_regions:
            raise ValidationError(f"holdout_goal_regions 在数据集中未匹配到任何集：{missing_regions}")
        by_rule["metadata"] = sorted(set(rule_indices))

    holdout_sorted = tuple(sorted(holdout_set))
    train_sorted = tuple(idx for idx in range(total) if idx not in holdout_set)
    if not train_sorted:
        raise ValidationError(f"留出后训练集为空（total={total}，holdout={list(holdout_sorted)}）")

    return SplitResult(
        total_episodes=total,
        train_episodes=train_sorted,
        holdout_episodes=holdout_sorted,
        holdout_by_rule=by_rule,
    )
