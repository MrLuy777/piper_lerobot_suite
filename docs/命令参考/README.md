# 命令参考

每个可执行脚本一份说明；脚本头部 `# docs:` 指向这里。脚本里只保留功能与设计思路，
参数、退出码、失败处理以本目录为准。

| 脚本 | 说明 | 所属步骤 |
|---|---|---|
| [activate](activate.md) | 进入项目环境（必须 `source`） | 00/01 软件环境 |
| [check-env](check-env.md) | 软件环境自检 | 00/01 软件环境 |
| [check-devices](check-devices.md) | 设备节点检查 | 00/02 组装与上电 |
| [check-config](check-config.md) | 配置自检 | 00/03 硬件信息 |
| [check-can](check-can.md) | CAN 链路检查 | 00/04 CAN 链路 |
| [check-state](check-state.md) | 从臂状态检查（只读） | 03/02 单从臂接入 |
| [run-pose](run-pose.md) | 姿态查看 / 下发目标 / 失能 / 保持 | 03/02 单从臂接入 |
| [run-infer](run-infer.md) | 实机推理（影子 / 闭环） | 03/04 实机推理 |
| [check-probe](check-probe.md) | 冒烟检查（四路 CAN + 两路相机） | 01/01 冒烟 |
| [check-record](check-record.md) | 采集前验收 | 01/03 正式采集 |
| [run-record](run-record.md) | 采集数据 | 01/03 正式采集 |
| [check-dataset](check-dataset.md) | 数据集校验 | 01/04 校验与归档 |
| [run-promote](run-promote.md) | 数据集归档 | 01/04 校验与归档 |
| [run-merge](run-merge.md) | 多数据集合并 | 01/04 校验与归档 |
| [run-train-smoke](run-train-smoke.md) | 训练烟测 | 02/01 训练烟测 |
| [run-train-act](run-train-act.md) | 正式训练（ACT） | 02/02 正式训练 |
| [run-eval-offline](run-eval-offline.md) | 离线评估（留出集误差） | 02/03 离线评估 |
| [tools-sync-upstream](tools-sync-upstream.md) | 同步 vendored 上游 | 维护 |
| [lib](lib.md) | 公共库、`PIPER_*` 配置、`configs/` 读取 | 全部 |

## 写作规则

- 脚本头部 3 行：`# docs:` 链接、功能一句、设计思路一句。
- 脚本内只写 `# 1)` 这类功能注释；不写用法、示例、退出码、失败处理。
- 错误信息只报事实（带编号）；处理办法写在对应文档的「失败处理」。
- 改脚本选项或行为时同步本目录；`tests/test_06_docs_contract.py` 会检查链接与选项覆盖。
- 不写会漂移的数字（如用例条数、PASS 项数），需要时写“全部 PASS”。

其他文档涉及脚本时只链接到本目录，不复制参数表。
