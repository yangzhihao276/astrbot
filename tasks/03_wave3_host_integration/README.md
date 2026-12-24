# Wave 3：AstrBot 宿主集成接线与纯离线 E2E 仿真（`03_wave3_host_integration/`）

> **上级索引**：[../README.md](../README.md)  
> **波次性质**：强串行集成门禁（`T3.1 → T3.2` 串行闭环，100% 通过后解锁 Wave 4 发布就绪验收）

---

## 1. 波次目标

在全部纯标准库核心模块经过 Wave 2 独立单测验证后，完成唯一宿主适配器 `main.py` 与 AstrBot v4.30.5 钩子体系的薄层接线，并通过纯离线的轻量级 AstrBot 桩环境在 `tests/test_main_integration.py` 中对多群隔离、多用户并发、`/reset` 恢复、命令过滤、内置块剥离、私聊边界、配置热生效与异常容错进行全链路端到端仿真验证。

---

## 2. 前置解锁条件

- Wave 2（[../02_wave2_core_modules/README.md](../02_wave2_core_modules/README.md)）全部 4 项子任务（`T2.1` ~ `T2.4`）100% 通过退出门禁并已集成到同一工作区。

---

## 3. 权威契约引用

- 架构选型与宿主适配边界：[../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)
- 数据模型与配置契约：[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)
- 模块接口与宿主钩子契约：[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)
- 提示词与群聊交互规范：[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)
- 波次研发与本地门禁手册：[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)
- AI 协作与验收规范：[../../AGENTS.md](../../AGENTS.md)

---

## 4. 子任务列表

| 任务 ID | 子任务书 | 执行方式 | 核心交付物 | 前置依赖 |
|---|---|---|---|---|
| `T3.1` | [01_main_hook_wiring.md](./01_main_hook_wiring.md) | 强串行门禁 | `main.py` | Wave 2 退出门禁 |
| `T3.2` | [02_offline_e2e_simulation.md](./02_offline_e2e_simulation.md) | 强串行门禁 | `tests/test_main_integration.py` | `T3.1` |

---

## 5. 并发策略

- Wave 3 存在明确先后依赖（`T3.2` 需加载并驱动 `T3.1` 产出的 `main.py`），必须按 **`T3.1 → T3.2` 严格串行** 推进。
- 单任务串行执行保持默认 `Workspace: "inherit"`（参见 [../../AGENTS.md](../../AGENTS.md) 第 3 节）。

---

## 6. 波次退出门禁

全部满足以下条件后，Wave 3 关闭并解锁 [../04_wave4_release_readiness/README.md](../04_wave4_release_readiness/README.md)：

1. `main.py` 为全仓唯一导入 `astrbot.*` 的文件，仅做薄层事件路由与模块装配，零业务逻辑堆积，绝不调用 `event.stop_event()`。
2. `tests/test_main_integration.py` 覆盖 8 大核心离线 E2E 场景且 100% 通过，不依赖真实 AstrBot 进程或在线网络。
3. 聚合验收命令全部以退出码 `0` 通过：
   ```bash
   uv run pytest -v
   uv run ruff check .
   uv run ruff format --check .
   uv run pyright
   ```
