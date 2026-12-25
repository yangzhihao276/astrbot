# 实施任务树总索引（`tasks/`）

> **所属项目**：`astrbot_plugin_group_awareness`（AstrBot v4.30.5 群聊共享视野与身份强识别插件）  
> **目录职责**：本目录为「实施任务树」，**仅存放模块化任务书与波次调度索引，严禁混放任何业务源码（`.py`）、配置成品或依赖锁文件**。  
> **阅读原则**：后续实施时按「总索引 → 当前波次目录 `README.md` → 当前子任务书 + 对应权威契约」逐级按需加载，保证每次子代理仅读取最小必要上下文。

---

## 1. 权威事实源与协作规范入口

任何架构设计、数据字段、接口签名、提示词文案与波次门禁规则均以 `docs/` 为单一事实源；若任务书与权威设计文档出现偏差，**必须先更新 `docs/` 事实源，再同步修订对应任务书**：

- 仓库总览与导航：[../README.md](../README.md)
- AI 协作与委派红线：[../AGENTS.md](../AGENTS.md)
- 架构选型与依赖边界：[../docs/01_architecture_and_boundaries.md](../docs/01_architecture_and_boundaries.md)
- 数据模型与配置契约：[../docs/02_data_and_config_contracts.md](../docs/02_data_and_config_contracts.md)
- 模块接口与宿主钩子契约：[../docs/03_interface_and_hook_contracts.md](../docs/03_interface_and_hook_contracts.md)
- 提示词与群聊交互规范：[../docs/04_prompt_and_interaction_spec.md](../docs/04_prompt_and_interaction_spec.md)
- 波次研发与门禁手册：[../docs/05_wave_development_handbook.md](../docs/05_wave_development_handbook.md)
- 脱敏部署交接模板：[../templates/deployment_handover.example.md](../templates/deployment_handover.example.md)

---

## 2. Wave 0 ~ Wave 5 总览表

| 波次 | 波次目录 | 核心目标 | 包含子任务 | 调度方式 | 解锁前置条件 | 波次退出门禁 |
|---|---|---|---|---|---|---|
| **Wave 0** | [00_wave0_foundation/](./00_wave0_foundation/README.md) | 插件元数据、17 项脱敏配置 Schema、本地工具链与 AST 边界/脱敏守卫 | [`T0.1`](./00_wave0_foundation/01_plugin_metadata_and_conf_schema.md)、[`T0.2`](./00_wave0_foundation/02_tooling_and_boundary_guard.md) | **强串行门禁**（推荐 `T0.1 → T0.2`） | 蓝图文档冻结完成 | 元数据与 Schema 合法脱敏，`uv` 工具链就绪，`test_architecture_boundaries.py` + `ruff` + `pyright` 100% 通过 |
| **Wave 1** | [01_wave1_contracts/](./01_wave1_contracts/README.md) | 冻结 v1.1 高性能不可变领域模型、端口 Protocol 与强类型指纹缓存配置解析器 | [`T1.1`](./01_wave1_contracts/01_core_models_and_ports.md)、[`T1.2`](./01_wave1_contracts/02_core_config_parser.md) | **强串行门禁**（`T1.1 → T1.2`） | Wave 0 退出门禁 100% 通过 | `models` / `ports` / `config` 契约冻结，单测、静态检查与 AST 守卫 100% 通过 |
| **Wave 2** | [02_wave2_core_modules/](./02_wave2_core_modules/README.md) | 4 个纯标准库核心领域模块并行实现与离线单测闭环 | [`T2.1`](./02_wave2_core_modules/01_core_identity_resolver.md)、[`T2.2`](./02_wave2_core_modules/02_core_ring_buffer.md)、[`T2.3`](./02_wave2_core_modules/03_core_message_formatter.md)、[`T2.4`](./02_wave2_core_modules/04_core_prompt_builder.md) | **波次内全并行**（4 项文件范围零重叠） | Wave 1 退出门禁 100% 通过 | 4 个核心模块单测、类型检查、Lint 与零 `astrbot` 依赖红线 100% 通过 |
| **Wave 3** | [03_wave3_host_integration/](./03_wave3_host_integration/README.md) | 唯一 AstrBot 宿主适配器 `main.py` 接线与纯离线 E2E 全链路仿真 | [`T3.1`](./03_wave3_host_integration/01_main_hook_wiring.md)、[`T3.2`](./03_wave3_host_integration/02_offline_e2e_simulation.md) | **强串行门禁**（`T3.1 → T3.2`） | Wave 2 全部 4 项任务 100% 通过 | `main.py` 钩子接线与 8 类 E2E 离线场景、全量测试与静态检查 100% 通过 |
| **Wave 4** | [04_wave4_release_readiness/](./04_wave4_release_readiness/README.md) | 运行态使用/排错文档完善、性能与内存基准门禁复核与人工上线确认交接 | [`T4.1`](./04_wave4_release_readiness/01_runtime_readme_and_troubleshooting.md)、[`T4.2`](./04_wave4_release_readiness/02_local_gate_and_handover.md) | **强串行门禁**（`T4.1 → T4.2`） | Wave 3 退出门禁 100% 通过 | 文档一致脱敏，全量本地离线门禁（含 `tests/test_performance.py`）100% 通过，产出人工上线确认清单（严禁擅自线上部署） |
| **Wave 5** | [05_wave5_followup_and_intent_gate/](./05_wave5_followup_and_intent_gate/README.md) | `v0.2.0`（契约 `v1.2`）增量迭代：27 项配置 Schema、只读 `peek_recent`、自然追问粘性窗口（功能 2）、可选轻量 LLM 意图门禁（功能 3）与异步生成器 E2E | [`T5.1`](./05_wave5_followup_and_intent_gate/01_contracts_schema_and_boundary_guard.md)、[`T5.2`](./05_wave5_followup_and_intent_gate/02_config_and_buffer_extensions.md)、[`T5.3`](./05_wave5_followup_and_intent_gate/03_core_followup_domain_module.md)、[`T5.4`](./05_wave5_followup_and_intent_gate/04_main_async_generator_and_e2e.md)、[`T5.5`](./05_wave5_followup_and_intent_gate/05_perf_docs_and_offline_release_gate.md) | **分阶段串并混合**（`T5.1 → (T5.2 ∥ T5.3) → T5.4 → T5.5`） | Wave 4 退出门禁 100% 通过且 `docs/` 契约 `v1.2` 冻结完成 | 27 项配置与契约 `v1.2` 全对齐，`core/followup.py` 零 `astrbot` 依赖，`main.py` 异步生成器离线 E2E 与性能基准全绿，全量门禁 100% 通过并产出 `v0.2.0` 人工灰度确认清单（严禁擅自线上部署） |

---

## 3. 波次依赖与门禁拓扑

```mermaid
flowchart TD
    G0["蓝图契约冻结"] --> T01["T0.1 插件元数据与配置 Schema"]
    T01 --> T02["T0.2 工具链与 AST 边界/脱敏守卫"]
    T02 --> Gate0{"Wave 0 门禁 100% 通过"}

    Gate0 --> T11["T1.1 core/models.py 与 core/ports.py"]
    T11 --> T12["T1.2 core/config.py 强类型解析器"]
    T12 --> Gate1{"Wave 1 契约门禁 100% 通过"}

    Gate1 --> T21["T2.1 core/identity.py"]
    Gate1 --> T22["T2.2 core/buffer.py"]
    Gate1 --> T23["T2.3 core/formatter.py"]
    Gate1 --> T24["T2.4 core/prompt_builder.py"]

    T21 --> Gate2{"Wave 2 全核心模块门禁 100% 通过"}
    T22 --> Gate2
    T23 --> Gate2
    T24 --> Gate2

    Gate2 --> T31["T3.1 main.py 宿主钩子接线"]
    T31 --> T32["T3.2 tests/test_main_integration.py 离线 E2E"]
    T32 --> Gate3{"Wave 3 集成门禁 100% 通过"}

    Gate3 --> T41["T4.1 README.md 运行态配置与排错指南"]
    T41 --> T42["T4.2 全量离线门禁与人工交接清单"]
    T42 --> Gate4{"Wave 4 门禁通过（v0.1.0 基线就绪）"}

    Gate4 --> T51["T5.1 契约 v1.2、27 项 Schema 与边界守卫"]
    T51 --> Gate51{"T5.1 契约底座冻结"}
    Gate51 --> T52["T5.2 core/config.py 与 core/buffer.py 扩展"]
    Gate51 --> T53["T5.3 core/followup.py 自然追问与意图门禁域模块"]
    T52 --> Gate52{"T5.2 与 T5.3 核心扩展门禁通过"}
    T53 --> Gate52
    Gate52 --> T54["T5.4 main.py 异步生成器改造与离线 E2E"]
    T54 --> T55["T5.5 性能基准、文档更新与 v0.2.0 离线发布门禁"]
    T55 --> Release["等待人工确认后灰度部署至目标宿主"]
```

---

## 4. 子代理派发与验收工作流摘要

详细规范见 [../AGENTS.md](../AGENTS.md) 与 [../docs/05_wave_development_handbook.md](../docs/05_wave_development_handbook.md)，执行时必须遵守以下核心纪律：

1. **职责分离与防递归**：
   - 主会话负责规划、波次调度、派发子代理与最终只读验收，不直接越权大范围编码或跑测；
   - 执行子代理在任务书限定文件范围内直接实施与验证，禁止再次委派。
2. **最小上下文加载**：
   - 派发单直接指向目标子任务书及其「允许读取」中列出的权威契约文档，不把无关波次与全仓文件塞入子代理上下文。
3. **串行门禁与并发隔离**：
   - 标为「强串行门禁」或「强串行底座」的任务必须逐项 100% 验收通过后才解锁下游；
   - Wave 2 四个核心模块任务（`T2.1` ~ `T2.4`）以及 Wave 5 中的 `T5.2` 与 `T5.3` 修改范围完全互斥，可并发派发，并在多写子代理并行时使用独立隔离工作区（如 `Workspace: "share"` 或 `"branch"`），待各子代理汇报通过后由主会话统一集成复核。
4. **脱敏与非侵入红线**：
   - 全流程（含测试夹具）严禁写入或构造真实/疑似 32 位十六进制 OpenID、真实个人昵称/外号/人设名、真实群号或真实服务器路径；文档中一律使用标准脱敏占位符（如 `<PARTNER_OPENID>`、`<FAST_INTENT_PROVIDER_ID>`），测试夹具统一使用语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`）；
   - 严禁修改 AstrBot 核心源码、宿主 `cmd_config.json` 或人设 `begin_dialogs`，严禁未经人工确认部署到真实服务器。
5. **Bug 修复闭环**：
   - 验收或回归中定位到代码/测试 Bug 时，须按 [../AGENTS.md](../AGENTS.md) 第 5 节先在本项目 GitHub Issues 登记 Issue（写明现象、复现步骤、根因与验收标准）再派发修复，commit message 引用 `Fixes #<编号>`。
