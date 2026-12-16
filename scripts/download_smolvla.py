#!/usr/bin/env python3
"""Download SmolVLA base weights and SmolVLM2 backbone locally for offline reuse."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

DEFAULT_SMOLVLA_REPO = "lerobot/smolvla_base"
DEFAULT_VLM_REPO = "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"


def _sanitize_socks_proxy() -> None:
    """``huggingface_hub`` uses ``httpx2``, which rejects ``socks://`` in ALL_PROXY."""
    for key in ("ALL_PROXY", "all_proxy"):
        val = os.environ.get(key, "")
        if val.startswith("socks://"):
            os.environ.pop(key, None)


def _patch_local_smolvla(smolvla_dir: Path, vlm_dir: Path) -> None:
    vlm_str = str(vlm_dir.resolve())

    cfg_path = smolvla_dir / "config.json"
    if cfg_path.is_file():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        if cfg.get("vlm_model_name") != vlm_str:
            cfg["vlm_model_name"] = vlm_str
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")

    pre_path = smolvla_dir / "policy_preprocessor.json"
    if pre_path.is_file():
        pre = json.loads(pre_path.read_text(encoding="utf-8"))
        changed = False
        for step in pre.get("steps", []):
            if step.get("registry_name") == "tokenizer_processor":
                step_cfg = step.setdefault("config", {})
                if step_cfg.get("tokenizer_name") != vlm_str:
                    step_cfg["tokenizer_name"] = vlm_str
                    changed = True
        if changed:
            pre_path.write_text(json.dumps(pre, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    repo_root = Path(__file__).resolve().parents[1]
    default_dest = repo_root.parent / "pretrained_models"

    parser = argparse.ArgumentParser(description="拉取 SmolVLA 预训练权重与 VLM 主干到本地目录")
    parser.add_argument("--dest", type=Path, default=default_dest, help=f"目标根目录（默认 {default_dest}）")
    parser.add_argument("--smolvla-repo", default=DEFAULT_SMOLVLA_REPO)
    parser.add_argument("--vlm-repo", default=DEFAULT_VLM_REPO)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    dest = args.dest.expanduser().resolve()
    smolvla_dir = dest / "smolvla_base"
    vlm_dir = dest / "SmolVLM2-500M-Video-Instruct"

    if args.dry_run:
        print(
            json.dumps(
                {
                    "smolvla_repo": args.smolvla_repo,
                    "smolvla_dir": str(smolvla_dir),
                    "vlm_repo": args.vlm_repo,
                    "vlm_dir": str(vlm_dir),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    _sanitize_socks_proxy()
    from huggingface_hub import snapshot_download

    smolvla_dir.mkdir(parents=True, exist_ok=True)
    vlm_dir.mkdir(parents=True, exist_ok=True)

    print(f"[download] {args.vlm_repo} -> {vlm_dir}", flush=True)
    snapshot_download(
        repo_id=args.vlm_repo,
        local_dir=str(vlm_dir),
        ignore_patterns=["*.msgpack", "*.h5", "*.ot"],
    )

    print(f"[download] {args.smolvla_repo} -> {smolvla_dir}", flush=True)
    snapshot_download(
        repo_id=args.smolvla_repo,
        local_dir=str(smolvla_dir),
        ignore_patterns=["*.ipynb", "*.gif"],
    )

    _patch_local_smolvla(smolvla_dir, vlm_dir)
    print(f"[done] 本地离线模型已就绪：\n  smolvla_base: {smolvla_dir}\n  vlm_backbone: {vlm_dir}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
