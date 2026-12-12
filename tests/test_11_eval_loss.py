"""eval_offline.py 的 loss 口径：对有效元素取平均，分母必须含 action 维度。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "lib"))

torch = pytest.importorskip("torch")

from eval_offline import masked_chunk_l1


def test_action_dim_is_in_denominator() -> None:
    """分母漏 action 维会把 loss 放大 action_dim 倍；失败=schema 3 的老 bug 回归"""
    pred = torch.zeros(1, 2, 3)
    target = torch.ones(1, 2, 3)
    mask = torch.ones(1, 2, 1)
    total, count = masked_chunk_l1(pred, target, mask)
    assert total == 6.0
    assert count == 6.0
    assert total / count == 1.0


def test_padded_steps_are_excluded() -> None:
    """padding 掉的 chunk 步既不进分子也不进分母；失败=短 chunk 的 loss 被低估"""
    pred = torch.zeros(1, 2, 3)
    target = torch.ones(1, 2, 3)
    mask = torch.tensor([[[1.0], [0.0]]])
    total, count = masked_chunk_l1(pred, target, mask)
    assert total == 3.0
    assert count == 3.0
    assert total / count == 1.0
