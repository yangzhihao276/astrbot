# Wave 2：纯标准库核心领域模块并行实施（`02_wave2_core_modules/`）

> **上级索引**：[../README.md](../README.md)  
> **波次性质**：契约冻结后的 **4 路全并行波次**（4 项子任务文件范围完全互斥，互不依赖彼此实现，全部通过后统一汇总门禁并解锁 Wave 3）

---

## 1. 波次目标

基于 Wave 1 冻结的 `core/models.py`、`core/ports.py` 与 `core/config.py`，并行实现插件的 4 个核心领域模块——身份强识别器、全群共享环形缓冲与增量游标、消息链清洗格式化器、`<system_reminder>` 提示词拼装与内置上下文剥离器——每个模块均严格解耦于 AstrBot 运行时，并在本地纯离线单测闭环。

---

## 2. 前置解锁条件

- Wave 1（[../01_wave1_contracts/README.md](../01_wave1_contracts/README.md)）退出门禁 100% 通过：
  - `core/models.py`、`core/ports.py`、`core/config.py` 已冻结且不再在本波次内变动。
  - `tests/test_models.py`、`tests/test_config.py`、`tests/test_architecture_boundaries.py` 全部通过。

---

## 3. 权威契约引用

- 架构选型与依赖边界：[../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)
- 数据模型与配置契约：[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)
- 模块接口与宿主钩子契约：[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)
- 提示词与群聊交互规范：[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)
- 波次研发与本地门禁手册：[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)
- AI 协作与并发隔离规范：[../../AGENTS.md](../../AGENTS.md)

---

## 4. 子任务列表

| 任务 ID | 子任务书 | 执行方式 | 核心交付物（互不重叠） | 前置依赖 |
|---|---|---|---|---|
| `T2.1` | [01_core_identity_resolver.md](./01_core_identity_resolver.md) | **可并行** | `core/identity.py`、`tests/test_identity.py` | Wave 1 退出门禁 |
| `T2.2` | [02_core_ring_buffer.md](./02_core_ring_buffer.md) | **可并行** | `core/buffer.py`、`tests/test_buffer.py` | Wave 1 退出门禁 |
| `T2.3` | [03_core_message_formatter.md](./03_core_message_formatter.md) | **可并行** | `core/formatter.py`、`tests/test_formatter.py` | Wave 1 退出门禁 |
| `T2.4` | [04_core_prompt_builder.md](./04_core_prompt_builder.md) | **可并行** | `core/prompt_builder.py`、`tests/test_prompt_builder.py` | Wave 1 退出门禁 |

---

## 5. 并发与工作区隔离策略

- **零重叠保证**：4 项子任务仅各自读写自己的 `core/<module>.py` 与 `tests/test_<module>.py`，彼此之间不直接导入对方具体实现（例如 `core/formatter.py` 仅依赖 `core/ports.py` 中的 `IdentityLookupPort`，不依赖 `core/identity.py`）。
- **并发派发方式**（对齐 [../../AGENTS.md](../../AGENTS.md) 第 3 节）：
  - 主会话可一次性并行派发 `T2.1` ~ `T2.4` 四个执行子代理；
  - 多写子代理同时执行时，统一使用隔离工作区（`Workspace: "share"` 或 `"branch"`），严禁多个写子代理无隔离地竞争修改同一工作副本；
  - 全部子代理完成并回报后，由主会话统一集成并执行下述聚合门禁验收。

---

## 6. 波次退出门禁

全部满足以下条件后，Wave 2 关闭并解锁 [../03_wave3_host_integration/README.md](../03_wave3_host_integration/README.md)：

1. `T2.1` ~ `T2.4` 四个子任务均已集成且各模块单测 100% 通过。
2. `tests/test_architecture_boundaries.py` 确认全部 4 个核心模块零 `astrbot` 导入、零第三方库依赖、彼此之间零横向交叉依赖、零脱敏违规。
3. 聚合验收命令全部以退出码 `0` 通过：
   ```bash
   uv run pytest tests/test_models.py tests/test_config.py tests/test_identity.py tests/test_buffer.py tests/test_formatter.py tests/test_prompt_builder.py tests/test_architecture_boundaries.py -v
   uv run ruff check core/ tests/
   uv run ruff format --check core/ tests/
   uv run pyright core/ tests/
   ```
