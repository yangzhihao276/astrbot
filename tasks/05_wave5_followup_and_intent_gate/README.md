# Wave 5：自然追问粘性窗口与轻量 LLM 意图门禁增量实施（`05_wave5_followup_and_intent_gate/`）

> **上级索引**：[../README.md](../README.md)  
> **波次性质**：`v0.2.0`（契约 `v1.2`）分阶段串并混合增量波次（`T5.1` 强串行底座 → `T5.2 ∥ T5.3` 双路并行 → `T5.4` 串行集成 → `T5.5` 串行发布前终审；**严禁擅自部署到真实服务器**，完成后交由人工确认灰度上线）

---

## 1. 波次目标

在完整守住 `v0.1.0` 全群共享视野、身份强识别、私聊零跨群记忆与非侵入架构红线的前提下，依据已冻结的 `docs/` 契约 `v1.2` 完成 `v0.2.0` 增量演进：将 WebUI 配置 Schema 扩展至 27 项（默认 `followup_enable=false` 零开销向后兼容）、扩展 `core/models.py` / `core/ports.py` / `core/config.py` / `core/buffer.py`（含零游标副作用 `peek_recent`）、新增纯标准库领域模块 `core/followup.py`（实现功能 2「群聊自然追问免 @ 粘性窗口」与功能 3「可选轻量 LLM 意图门禁」规则/Prompt/解析逻辑）、将 `main.py` Hook 1 升级为异步生成器 `AsyncIterator[ProviderRequest]` 并通过全量离线 E2E、性能基准与脱敏发布门禁。

---

## 2. 前置解锁条件

- Wave 4（[../04_wave4_release_readiness/README.md](../04_wave4_release_readiness/README.md)）全部子任务（`T4.1`、`T4.2`）100% 通过退出门禁，`v0.1.0` 基线全量单测、离线 E2E 与性能基准全绿。
- `docs/` 权威事实源（`01` ~ `05`）已升级并冻结至契约 `v1.2`（27 项配置键、`core/followup.py` 边界与异步生成器钩子规范明确无歧义）。

---

## 3. 权威契约引用

- 架构选型与依赖边界：[../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)
- 数据模型与 27 项配置契约：[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)
- 模块接口与宿主钩子契约：[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)
- 提示词、追问规则与意图门禁规范：[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)
- 波次研发与本地门禁手册：[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)
- 脱敏部署交接模板：[../../templates/deployment_handover.example.md](../../templates/deployment_handover.example.md)
- AI 协作与并发隔离规范：[../../AGENTS.md](../../AGENTS.md)

---

## 4. 子任务列表

| 任务 ID | 子任务书 | 执行方式 | 核心交付物 | 前置依赖 |
|---|---|---|---|---|
| `T5.1` | [01_contracts_schema_and_boundary_guard.md](./01_contracts_schema_and_boundary_guard.md) | 强串行底座 | `metadata.yaml`、`pyproject.toml`、`_conf_schema.json`（27 项）、`templates/plugin_config.example.json`、`core/models.py`（v1.2 + 4 DTO）、`core/ports.py`、`tests/test_architecture_boundaries.py`、`tests/test_models.py` | Wave 4 退出门禁 & `docs/` v1.2 冻结 |
| `T5.2` | [02_config_and_buffer_extensions.md](./02_config_and_buffer_extensions.md) | **可并行**（与 `T5.3` 文件互斥） | `core/config.py`（27 键解析与指纹快路径）、`core/buffer.py`（只读 `peek_recent`）、`tests/test_config.py`、`tests/test_buffer.py` | `T5.1` |
| `T5.3` | [03_core_followup_domain_module.md](./03_core_followup_domain_module.md) | **可并行**（与 `T5.2` 文件互斥） | `core/followup.py`（双层 LRU 粘性窗口 + 追问判定 + 意图门禁 Prompt/解析）、`tests/test_followup.py` | `T5.1` |
| `T5.4` | [04_main_async_generator_and_e2e.md](./04_main_async_generator_and_e2e.md) | 强串行门禁 | `main.py`（Hook 1 异步生成器 + `in_flight` 防重入 + 意图门禁 + Hook 3 解耦）、`tests/test_main_integration.py` | `T5.2` & `T5.3` |
| `T5.5` | [05_perf_docs_and_offline_release_gate.md](./05_perf_docs_and_offline_release_gate.md) | 强串行门禁（终审） | `core/__init__.py`（如需导出对齐）、`tests/test_performance.py`、`README.md`、`templates/deployment_handover.example.md`、全量离线门禁与 `v0.2.0` 人工灰度确认清单 | `T5.4` |

---

## 5. 并发与工作区隔离策略

- **阶段 1（强串行底座）**：先单独派发 `T5.1`（`Workspace: "inherit"`），冻结 `v0.2.0` 版本元数据、27 项配置 Schema、契约 `v1.2` 模型/端口以及 AST 架构守卫；仅当 `T5.1` 100% 验收通过后，方可解锁阶段 2。
- **阶段 2（双路并行、零重叠保证）**：`T5.2` 仅读写 `core/config.py`、`core/buffer.py`、`tests/test_config.py`、`tests/test_buffer.py`，`T5.3` 仅读写 `core/followup.py`、`tests/test_followup.py`，两者修改范围完全互斥且互不依赖对方实现。主会话可并行派发 `T5.2` 与 `T5.3`，多写并行时统一使用隔离工作区（`Workspace: "share"` 或 `"branch"`，参见 [../../AGENTS.md](../../AGENTS.md) 第 3 节），待两项子代理均汇报通过后由主会话统一集成并复核聚合门禁。
- **阶段 3（强串行集成）**：待 `T5.2` 与 `T5.3` 集成闭环后，串行派发 `T5.4`（`Workspace: "inherit"`）完成 `main.py` 异步生成器升级与离线 E2E 全链路仿真。
- **阶段 4（强串行收口）**：待 `T5.4` 100% 通过后，串行派发 `T5.5`（`Workspace: "inherit"`）同步性能基准、更新 `README.md` 与交接模板并执行全仓最终离线门禁。

---

## 6. 波次退出门禁与发布红线

全部满足以下条件后，`v0.2.0`（契约 `v1.2`）进入「本地闭环完成、等待人工确认灰度上线」状态：

1. `metadata.yaml`（`v0.2.0`）、`pyproject.toml`（`0.2.0` 且 `dependencies == []`）、`_conf_schema.json`（27 项）、`templates/plugin_config.example.json`（27 项）、`core/models.py`（`CONTRACT_VERSION == "1.2"`）、`core/config.py` 与 `README.md` 七处配置键与脱敏默认值 100% 对齐。
2. `tests/test_architecture_boundaries.py` 确认 `core/followup.py` 及全部 `core/*.py` 零 `astrbot` 导入、零第三方库依赖、依赖矩阵完全合规，`main.py` 无 `stop_event()` 调用，全仓脱敏扫描 0 违规。
3. 全量本地离线门禁（覆盖全部 10 个测试文件，含 `tests/test_followup.py`、`tests/test_main_integration.py` 与 `tests/test_performance.py`）全部以退出码 `0` 通过：
   ```bash
   uv run ruff check .
   uv run ruff format --check .
   uv run pyright
   uv run pytest -v
   uv run pytest tests/test_performance.py -v
   ```
4. `templates/deployment_handover.example.md` 已同步 `v0.2.0` 分阶段灰度与回退检查项，完整人工灰度确认清单已交付主会话。
5. **严格禁止越权线上操作**：本波次绝不执行 SSH、服务器拷贝、重启远端 AstrBot 或修改真实线上配置文件，一切真实环境部署须待人工明确确认后按交接清单灰度执行。
