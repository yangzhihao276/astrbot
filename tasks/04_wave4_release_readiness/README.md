# Wave 4：运行态文档、全量本地门禁与人工交接就绪（`04_wave4_release_readiness/`）

> **上级索引**：[../README.md](../README.md)  
> **波次性质**：强串行发布前门禁（`T4.1 → T4.2` 串行收口；**严禁擅自部署到真实服务器**，完成后交由人工确认上线）

---

## 1. 波次目标

在全部代码与离线测试闭环后，补齐面向运维者的安装说明、WebUI 17 项配置说明与排错指南，并执行全仓库最终离线质量门禁、架构红线复核、全仓脱敏审计与脱敏交接模板核验，向运维者交付可直接审阅的人工上线确认清单。

---

## 2. 前置解锁条件

- Wave 3（[../03_wave3_host_integration/README.md](../03_wave3_host_integration/README.md)）退出门禁 100% 通过，`main.py` 与全仓测试（含离线 E2E 仿真）无失败项。

---

## 3. 权威契约引用

- 项目总览入口：[../../README.md](../../README.md)
- 数据模型与 17 项配置契约：[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)
- 提示词与群聊交互规范：[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)
- 波次研发与发布确认手册：[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)
- 脱敏部署交接模板：[../../templates/deployment_handover.example.md](../../templates/deployment_handover.example.md)
- AI 协作与验收规范：[../../AGENTS.md](../../AGENTS.md)

---

## 4. 子任务列表

| 任务 ID | 子任务书 | 执行方式 | 核心交付物 | 前置依赖 |
|---|---|---|---|---|
| `T4.1` | [01_runtime_readme_and_troubleshooting.md](./01_runtime_readme_and_troubleshooting.md) | 强串行门禁 | 更新根目录 `README.md` | Wave 3 退出门禁 |
| `T4.2` | [02_local_gate_and_handover.md](./02_local_gate_and_handover.md) | 强串行门禁（终审） | 全量离线门禁报告、核验 `templates/deployment_handover.example.md`、产出人工上线确认清单 | `T4.1` |

---

## 5. 并发策略

- 必须按 **`T4.1 → T4.2` 严格串行** 执行：先完成 `README.md` 运行态文档补全，再由 `T4.2` 对整个仓库（包括更新后的 `README.md` 与脱敏模板）执行最终一揽子离线门禁与交接审计。
- 串行任务保持默认 `Workspace: "inherit"`（参见 [../../AGENTS.md](../../AGENTS.md) 第 3 节）。

---

## 6. 波次退出门禁与发布红线

全部满足以下条件后，项目进入「本地闭环完成、等待人工确认上线」状态：

1. 根目录 `README.md` 已完整补充安装步骤、WebUI 17 项配置说明与排错指南，且与 `_conf_schema.json`、设计契约 100% 一致、零敏感信息。
2. 全量本地离线门禁（含性能与内存基准测试 `tests/test_performance.py`）全部以退出码 `0` 通过：
   ```bash
   uv run ruff check .
   uv run ruff format --check .
   uv run pyright
   uv run pytest -v
   uv run pytest tests/test_performance.py -v
   ```
3. `templates/deployment_handover.example.md` 核验通过，人工上线确认清单已交付主会话。
4. **严格禁止越权线上操作**：本波次绝不执行 SSH、服务器拷贝、重启远端 AstrBot 或修改真实线上配置文件，一切真实环境部署须待人工明确确认后按交接清单执行。
