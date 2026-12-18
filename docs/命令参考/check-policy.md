# `piper-suite check policy`

只读检查 LeRobot checkpoint 的特征契约、动作维度与分块参数（纯 JSON 解析，不加载 PyTorch 权重、不依赖训练集，也不接触硬件）。

## 用法

```bash
piper-suite check policy <checkpoint> [--machine configs/machine.toml] [--width W] [--height H]
```

`<checkpoint>` 可直接指向 `.../checkpoints/<step>/pretrained_model`，或其包含 `pretrained_model/config.json` 的上一级 `<step>` 目录。

## 校验内容

- 读取 `<checkpoint>/config.json`（及可选的 `policy_preprocessor.json` 中 `rename_map`）；
- 核对输入契约是否符合标准 3 路（`observation.state`、`observation.images.external`、`observation.images.wrist`），拦截旧 8 路等多余特征；
- 若存在 `machine.toml`（或指定 `--machine` / `--width` / `--height`），核对视觉特征分辨率是否与当前相机配置匹配（如模型带 `resize_imgs_with_padding` 则检查 3 通道有效性）；
- 核对 `output_features.action` 维度（默认 7 维，带 `max_action_dim` 时检查 `[7, max_action_dim]`）；
- 输出 `policy_type`、`chunk_size`、`n_action_steps`、`rename_map`、`input_features`、`output_features` 与 `issues` JSON 报告。

## 退出码

- `0`：契约通过（`ok == true`）
- `2`：checkpoint 目录缺失或 `config.json` / `policy_preprocessor.json` 解析失败
- `3`：特征契约、动作维度或相机分辨率不匹配（`issues` 非空）
