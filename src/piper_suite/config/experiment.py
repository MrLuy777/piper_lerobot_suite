"""Experiment configuration loader and validator for training and offline evaluation."""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from piper_suite.errors import UsageError, ValidationError
from piper_suite.specs import VALID_GOAL_REGIONS

TASK_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
TRAIN_MODES = frozenset({"train", "train+eval"})
PRECISIONS = frozenset({"auto", "bf16", "fp16", "fp32"})
STEPS_PER_EPISODE = 300
TRAIN_META_KEYS = frozenset(
    {
        "mode",
        "dataset_root",
        "train_task_name",
        "task_name",
        "output_parent",
        "steps",
        "batch_size",
        "precision",
    }
)
EVAL_KEYS = frozenset(
    {
        "mode",
        "run",
        "checkpoint",
        "dataset_root",
        "episodes",
        "train_episodes",
        "allow_train_episodes",
        "output_parent",
    }
)
RECORD_KEYS = frozenset(
    {
        "mode",
        "task",
        "data_task_name",
        "layout_id",
        "goal_region",
        "goal_sequence",
        "episodes",
        "episode_seconds",
        "fps",
        "reset_seconds",
        "confirm_episodes",
        "display_data",
        "preview",
        "captures_dir",
        "root",
        "repo_id",
    }
)


@dataclass(frozen=True)
class DatasetInfo:
    """Minimal dataset metadata loaded from ``meta/info.json``."""

    root: Path
    total_episodes: int
    total_frames: int
    fps: float
    codebase_version: str


@dataclass(frozen=True)
class TrainExperimentConfig:
    """Validated training experiment specification."""

    mode: str
    train_task_name: str
    dataset: DatasetInfo
    output_parent: Path
    steps: int | None
    batch_size: int
    precision: str
    lerobot_config: dict[str, Any] = field(default_factory=dict)

    @property
    def task_name(self) -> str:
        """Backward-compatible alias for ``train_task_name``."""
        return self.train_task_name

    @property
    def policy_type(self) -> str:
        policy = self.lerobot_config.get("policy") or {}
        explicit = str(policy.get("type") or "").strip()
        if explicit:
            return explicit
        raw_path = str(policy.get("path") or "").strip()
        if raw_path:
            cfg_file = Path(raw_path).expanduser() / "config.json"
            if cfg_file.is_file():
                try:
                    data = json.loads(cfg_file.read_text(encoding="utf-8"))
                    if data.get("type"):
                        return str(data["type"])
                except (OSError, json.JSONDecodeError):
                    pass
            return f"pretrained:{raw_path}"
        return ""


@dataclass(frozen=True)
class EvalExperimentConfig:
    """Validated offline evaluation experiment specification."""

    run: Path
    checkpoint: str | int | list[int | str]
    dataset: DatasetInfo
    episodes: tuple[int, ...]
    train_episodes: str | tuple[int, ...]
    allow_train_episodes: bool
    output_parent: Path


@dataclass(frozen=True)
class RecordExperimentConfig:
    """Validated data collection experiment specification."""

    task: str
    data_task_name: str
    layout_id: str
    goal_sequence: tuple[str, ...]
    episodes: int
    episode_seconds: float
    fps: int
    reset_seconds: float
    confirm_episodes: bool
    display_data: bool | None
    preview: bool
    captures_dir: Path | None = None
    root: Path | None = None
    repo_id: str | None = None


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise UsageError(f"无法读取实验配置 {path}：{exc}") from exc

    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValidationError(f"YAML 语法错误（{path}）：{exc}") from exc

    if not isinstance(data, dict):
        raise ValidationError(f"{path} 顶层必须是 YAML 映射")
    return data


def _read_dataset_info(root: Path) -> DatasetInfo:
    info_path = root / "meta" / "info.json"
    if not info_path.is_file():
        raise ValidationError(f"不是有效的 LeRobot 数据集根（缺 meta/info.json）：{root}")
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValidationError(f"meta/info.json 不是合法 JSON（{info_path}）：{exc}") from exc

    episodes = int(info.get("total_episodes") or 0)
    frames = int(info.get("total_frames") or 0)
    fps = float(info.get("fps") or 0)
    if episodes <= 0:
        raise ValidationError(f"meta/info.json 的 total_episodes 无效：{episodes}")
    return DatasetInfo(
        root=root,
        total_episodes=episodes,
        total_frames=frames,
        fps=fps,
        codebase_version=str(info.get("codebase_version") or ""),
    )


def _require_path(value: object, label: str, *, allow_relative: bool = False) -> Path:
    if not value or not isinstance(value, str):
        raise ValidationError(f"{label} 必须是非空路径字符串")
    path = Path(value).expanduser()
    if not allow_relative and not path.is_absolute():
        raise ValidationError(f"{label} 必须是绝对路径，当前为 {path}")
    return path


def _require_positive_int(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValidationError(f"{label} 必须是正整数，当前为 {value!r}")
    return value


def _require_int_list(value: object, label: str) -> list[int]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError(f"{label} 必须是整数列表，当前为 {value!r}")
    result: list[int] = []
    for item in value:
        if not isinstance(item, int) or isinstance(item, bool):
            raise ValidationError(f"{label} 必须全部为整数，当前含 {item!r}")
        result.append(item)
    deduped = sorted(set(result))
    if len(deduped) != len(result):
        raise ValidationError(f"{label} 含重复索引：{result}")
    return deduped


def _require_str_tuple(value: object, label: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValidationError(f"{label} 必须是非空字符串列表，当前为 {value!r}")
    return tuple(item.strip() for item in value)


def load_train_experiment(
    path: Path | str,
    *,
    dataset_root_override: str | Path | None = None,
    output_parent_override: str | Path | None = None,
    task_name_override: str | None = None,
    steps_override: int | None = None,
    batch_size_override: int | None = None,
    precision_override: str | None = None,
) -> TrainExperimentConfig:
    """Load and validate a training experiment YAML configuration.

    Supports both the new ``experiment:`` header and legacy ``_run:`` header.
    """
    config_path = Path(path)
    raw = _load_yaml(config_path)

    if "experiment" in raw and "_run" in raw:
        raise ValidationError(f"{config_path} 不能同时包含 experiment 和 _run 段")

    meta_key = "experiment" if "experiment" in raw else ("_run" if "_run" in raw else "")
    if not meta_key or not isinstance(raw.get(meta_key), dict):
        raise ValidationError(f"{config_path} 缺少 experiment: 段")

    meta = dict(raw[meta_key])
    unknown = sorted(set(meta) - TRAIN_META_KEYS)
    if unknown:
        raise ValidationError(f"{meta_key} 有未知字段 {unknown}，只接受 {sorted(TRAIN_META_KEYS)}")

    mode = str(meta.get("mode") or "train").strip()
    if mode not in TRAIN_MODES:
        raise ValidationError(f"{meta_key}.mode 只能是 {sorted(TRAIN_MODES)}，当前为 {mode!r}")

    raw_train_task = meta.get("train_task_name")
    legacy_task_name = meta.get("task_name")
    if (
        raw_train_task is not None
        and legacy_task_name is not None
        and str(raw_train_task).strip() != str(legacy_task_name).strip()
    ):
        raise ValidationError(
            f"{meta_key} 不能同时指定不一致的 train_task_name ({raw_train_task!r}) 与 task_name ({legacy_task_name!r})"
        )
    train_task_name = str(task_name_override or raw_train_task or legacy_task_name or "").strip()
    if not train_task_name:
        raise ValidationError(f"{meta_key}.train_task_name 不能为空")
    if not TASK_NAME_RE.match(train_task_name):
        raise ValidationError(
            f"{meta_key}.train_task_name 只允许字母、数字、下划线、点与连字符：{train_task_name}"
        )

    raw_dataset = str(dataset_root_override) if dataset_root_override else meta.get("dataset_root")
    dataset_root = _require_path(raw_dataset, f"{meta_key}.dataset_root")
    dataset_info = _read_dataset_info(dataset_root)

    raw_output = str(output_parent_override) if output_parent_override else meta.get("output_parent")
    output_parent = _require_path(raw_output, f"{meta_key}.output_parent")

    raw_steps = steps_override if steps_override is not None else meta.get("steps")
    steps = _require_positive_int(raw_steps, f"{meta_key}.steps") if raw_steps is not None else None

    raw_batch = batch_size_override if batch_size_override is not None else meta.get("batch_size", 8)
    batch_size = _require_positive_int(raw_batch, f"{meta_key}.batch_size")

    precision = str(precision_override or meta.get("precision") or "auto").strip().lower()
    if precision not in PRECISIONS:
        raise ValidationError(
            f"{meta_key}.precision 只能是 {sorted(PRECISIONS)}，当前为 {precision!r}"
        )

    lerobot_config = {k: copy.deepcopy(v) for k, v in raw.items() if k != meta_key}
    policy = lerobot_config.get("policy")
    if not isinstance(policy, dict) or not (
        str(policy.get("type") or "").strip() or str(policy.get("path") or "").strip()
    ):
        raise ValidationError(f"{config_path} 缺少 policy.type 或 policy.path")

    dataset_cfg = lerobot_config.get("dataset")
    if dataset_cfg is not None:
        if not isinstance(dataset_cfg, dict):
            raise ValidationError(f"{config_path} 的 dataset 必须是映射")
        raw_eps = dataset_cfg.get("episodes")
        if raw_eps is not None:
            eps_list = _require_int_list(raw_eps, "dataset.episodes")
            if not eps_list:
                raise ValidationError("dataset.episodes 不能为空列表")
            bad_eps = [idx for idx in eps_list if idx < 0 or idx >= dataset_info.total_episodes]
            if bad_eps:
                raise ValidationError(
                    f"dataset.episodes 越界（共 {dataset_info.total_episodes} 集）：{bad_eps}"
                )
        else:
            eps_list = list(range(dataset_info.total_episodes))

        raw_excl = dataset_cfg.get("exclude_episodes")
        if raw_excl is not None:
            excl_list = _require_int_list(raw_excl, "dataset.exclude_episodes")
            bad_excl = [idx for idx in excl_list if idx < 0 or idx >= dataset_info.total_episodes]
            if bad_excl:
                raise ValidationError(
                    f"dataset.exclude_episodes 越界（共 {dataset_info.total_episodes} 集）：{bad_excl}"
                )
        else:
            excl_list = []

        if not [idx for idx in eps_list if idx not in set(excl_list)]:
            raise ValidationError("过滤 dataset.exclude_episodes 后训练集为空")

        raw_split = dataset_cfg.get("eval_split", 0.0)
        if (
            isinstance(raw_split, bool)
            or not isinstance(raw_split, (int, float))
            or not (0.0 <= float(raw_split) < 1.0)
        ):
            raise ValidationError(f"dataset.eval_split 必须在 [0.0, 1.0) 内，当前为 {raw_split!r}")

    return TrainExperimentConfig(
        mode=mode,
        train_task_name=train_task_name,
        dataset=dataset_info,
        output_parent=output_parent,
        steps=steps,
        batch_size=batch_size,
        precision=precision,
        lerobot_config=lerobot_config,
    )


def render_lerobot_train_config(
    config: TrainExperimentConfig,
    *,
    output_dir: Path,
    use_amp: bool | None = None,
    effective_train_episodes: int | None = None,
) -> dict[str, Any]:
    """Render a sanitized dict consumable by ``lerobot-train`` (no suite-only headers)."""
    rendered = copy.deepcopy(config.lerobot_config)
    policy = rendered.setdefault("policy", {})
    if str(policy.get("path") or "").strip():
        # LeRobot parser rejects having both policy.path and policy.type.
        policy.pop("type", None)
        raw_path = str(policy["path"]).strip()
        if raw_path.startswith("~"):
            policy["path"] = str(Path(raw_path).expanduser())
    policy["push_to_hub"] = False

    dataset = rendered.setdefault("dataset", {})
    dataset["repo_id"] = config.train_task_name
    dataset["root"] = str(config.dataset.root)
    dataset.setdefault("use_imagenet_stats", False)

    if use_amp is not None:
        policy["use_amp"] = use_amp

    if effective_train_episodes is None:
        base = dataset.get("episodes")
        total = len(base) if isinstance(base, list) else config.dataset.total_episodes
        excl = set(dataset.get("exclude_episodes") or ())
        selected = total - len(excl & set(base if isinstance(base, list) else range(config.dataset.total_episodes)))
        effective_train_episodes = max(1, selected)

    steps = config.steps if config.steps is not None else effective_train_episodes * STEPS_PER_EPISODE
    rendered["steps"] = steps
    rendered["batch_size"] = config.batch_size
    rendered["output_dir"] = str(output_dir)
    return rendered


def load_eval_experiment(
    path: Path | str,
    *,
    run_override: str | Path | None = None,
    dataset_root_override: str | Path | None = None,
    output_parent_override: str | Path | None = None,
    allow_train_override: bool = False,
) -> EvalExperimentConfig:
    """Load and validate an offline evaluation experiment YAML configuration."""
    config_path = Path(path)
    raw = _load_yaml(config_path)

    unknown = sorted(set(raw) - EVAL_KEYS)
    if unknown:
        raise ValidationError(f"评估配置有未知字段 {unknown}，只接受 {sorted(EVAL_KEYS)}")
    if raw.get("mode") != "eval":
        raise ValidationError(f"mode 必须是 'eval'，当前为 {raw.get('mode')!r}")

    run_path = _require_path(str(run_override) if run_override else raw.get("run"), "run")
    raw_dataset = str(dataset_root_override) if dataset_root_override else raw.get("dataset_root")
    dataset_root = _require_path(raw_dataset, "dataset_root")
    dataset_info = _read_dataset_info(dataset_root)

    raw_output = str(output_parent_override) if output_parent_override else raw.get("output_parent")
    output_parent = _require_path(raw_output, "output_parent")

    episodes = _require_int_list(raw.get("episodes"), "episodes")
    if not episodes:
        raise ValidationError("episodes 必须是非空整数列表")
    bad = [idx for idx in episodes if idx < 0 or idx >= dataset_info.total_episodes]
    if bad:
        raise ValidationError(
            f"episodes 越界（共 {dataset_info.total_episodes} 集）：{bad}"
        )

    raw_train = raw.get("train_episodes", [])
    if raw_train == "rest":
        train_episodes: str | tuple[int, ...] = "rest"
    else:
        train_list = _require_int_list(raw_train, "train_episodes")
        bad_train = [idx for idx in train_list if idx < 0 or idx >= dataset_info.total_episodes]
        if bad_train:
            raise ValidationError(
                f"train_episodes 越界（共 {dataset_info.total_episodes} 集）：{bad_train}"
            )
        if set(train_list) & set(episodes):
            raise ValidationError(
                f"train_episodes 与 episodes 有重叠：{sorted(set(train_list) & set(episodes))}"
            )
        train_episodes = tuple(train_list)

    checkpoint = raw.get("checkpoint", "latest")
    if isinstance(checkpoint, bool) or checkpoint is None:
        raise ValidationError(f"checkpoint 不合法：{checkpoint!r}")
    if isinstance(checkpoint, list) and not checkpoint:
        raise ValidationError("checkpoint 列表不能为空")

    allow_train = bool(raw.get("allow_train_episodes", False)) or allow_train_override

    return EvalExperimentConfig(
        run=run_path,
        checkpoint=checkpoint,
        dataset=dataset_info,
        episodes=tuple(episodes),
        train_episodes=train_episodes,
        allow_train_episodes=allow_train,
        output_parent=output_parent,
    )


def _require_nonempty_str(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{label} 必须是非空字符串，当前为 {value!r}")
    return value.strip()


def _require_positive_number(value: object, label: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or float(value) <= 0.0:
        raise ValidationError(f"{label} 必须是正数，当前为 {value!r}")
    return float(value)


def _require_nonnegative_number(value: object, label: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool) or float(value) < 0.0:
        raise ValidationError(f"{label} 不能为负数，当前为 {value!r}")
    return float(value)


def _require_bool(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise ValidationError(f"{label} 必须是布尔值，当前为 {value!r}")
    return value


def load_record_experiment(path: Path | str) -> RecordExperimentConfig:
    """Load and validate a data collection YAML configuration."""
    config_path = Path(path)
    raw = _load_yaml(config_path)

    unknown = sorted(set(raw) - RECORD_KEYS)
    if unknown:
        raise ValidationError(f"采集配置有未知字段 {unknown}，只接受 {sorted(RECORD_KEYS)}")
    if raw.get("mode") != "record":
        raise ValidationError(f"mode 必须是 'record'，当前为 {raw.get('mode')!r}")

    task = _require_nonempty_str(raw.get("task"), "task")
    raw_short = raw.get("data_task_name")
    if raw_short is None:
        if not TASK_NAME_RE.match(task):
            raise ValidationError(
                "task 包含空格或特殊字符，必须显式配置 data_task_name（只允许字母、数字、下划线、点与连字符）"
            )
        data_task_name = task
    else:
        data_task_name = _require_nonempty_str(raw_short, "data_task_name")
        if not TASK_NAME_RE.match(data_task_name):
            raise ValidationError(
                f"data_task_name 只允许字母、数字、下划线、点与连字符：{data_task_name}"
            )

    layout_id = _require_nonempty_str(raw.get("layout_id"), "layout_id")
    episodes = _require_positive_int(raw.get("episodes"), "episodes")
    episode_seconds = _require_positive_number(raw.get("episode_seconds"), "episode_seconds")
    fps = _require_positive_int(raw.get("fps"), "fps")

    raw_region = raw.get("goal_region")
    raw_sequence = raw.get("goal_sequence")
    if raw_region is not None and raw_sequence is not None:
        raise ValidationError("goal_region 与 goal_sequence 不能同时配置")
    if raw_sequence is not None:
        goals = _require_str_tuple(raw_sequence, "goal_sequence")
        if len(goals) != episodes:
            raise ValidationError(f"goal_sequence 长度为 {len(goals)}，但 episodes 为 {episodes}")
    elif raw_region is not None:
        region = _require_nonempty_str(raw_region, "goal_region")
        goals = tuple([region] * episodes)
    else:
        raise ValidationError("必须配置 goal_region 或 goal_sequence")

    bad_goals = [g for g in goals if g not in VALID_GOAL_REGIONS]
    if bad_goals:
        raise ValidationError(f"goal_region 只能是 {sorted(VALID_GOAL_REGIONS)}，当前含 {bad_goals}")

    reset_seconds = _require_nonnegative_number(raw.get("reset_seconds", 0.0), "reset_seconds")
    confirm_episodes = _require_bool(raw.get("confirm_episodes", True), "confirm_episodes")
    preview = _require_bool(raw.get("preview", False), "preview")

    raw_display = raw.get("display_data", "auto")
    if raw_display == "auto":
        display_data: bool | None = None
    elif isinstance(raw_display, bool):
        display_data = raw_display
    else:
        raise ValidationError(f"display_data 只能是 'auto' / true / false，当前为 {raw_display!r}")

    captures_dir = (
        _require_path(raw.get("captures_dir"), "captures_dir", allow_relative=True).resolve()
        if raw.get("captures_dir") is not None
        else None
    )
    root = (
        _require_path(raw.get("root"), "root", allow_relative=True).resolve()
        if raw.get("root") is not None
        else None
    )
    repo_id = (
        _require_nonempty_str(raw.get("repo_id"), "repo_id")
        if raw.get("repo_id") is not None
        else None
    )

    return RecordExperimentConfig(
        task=task,
        data_task_name=data_task_name,
        layout_id=layout_id,
        goal_sequence=goals,
        episodes=episodes,
        episode_seconds=episode_seconds,
        fps=fps,
        reset_seconds=reset_seconds,
        confirm_episodes=confirm_episodes,
        display_data=display_data,
        preview=preview,
        captures_dir=captures_dir,
        root=root,
        repo_id=repo_id,
    )
