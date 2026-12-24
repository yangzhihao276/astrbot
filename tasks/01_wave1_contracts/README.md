# Wave 1：核心数据模型、端口协议与配置契约冻结（`01_wave1_contracts/`）

> **上级索引**：[../README.md](../README.md)  
> **波次性质**：强串行契约门禁（Wave 1 全部通过并冻结 v1.1 高性能契约后，方可解锁 Wave 2 四路并行开发）

---

## 1. 波次目标

在进入核心业务模块实现前，先落地纯 Python 标准库的领域数据结构（`core/models.py`）、跨模块协作接口协议（`core/ports.py`）与 17 项 WebUI 配置强类型解析器（`core/config.py`），把「数据形状」「接口签名」「脏配置兜底规则」彻底冻结为可静态检查与单测验证的代码事实。

---

## 2. 前置解锁条件

- Wave 0（[../00_wave0_foundation/README.md](../00_wave0_foundation/README.md)）全部子任务（`T0.1`、`T0.2`）100% 通过退出门禁。
- `tests/test_architecture_boundaries.py`、`ruff` 与 `pyright` 可正常离线执行。

---

## 3. 权威契约引用

- 架构选型与依赖边界：[../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)
- 数据模型与 17 项配置契约：[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)
- 模块接口与宿主钩子契约：[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)
- 波次研发与本地门禁手册：[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)
- AI 协作与验收规范：[../../AGENTS.md](../../AGENTS.md)

---

## 4. 子任务列表

| 任务 ID | 子任务书 | 执行方式 | 核心交付物 | 前置依赖 |
|---|---|---|---|---|
| `T1.1` | [01_core_models_and_ports.md](./01_core_models_and_ports.md) | 强串行门禁 | `core/models.py`、`core/ports.py`、`tests/test_models.py` | Wave 0 退出门禁 |
| `T1.2` | [02_core_config_parser.md](./02_core_config_parser.md) | 强串行门禁 | `core/config.py`、`tests/test_config.py` | `T1.1` |

---

## 5. 并发策略

- Wave 1 内存在硬依赖（`core/config.py` 依赖 `core/models.py` 中冻结的 `PluginSettings` 等模型），必须按 **`T1.1 → T1.2` 严格串行** 执行。
- 串行单任务派发保持默认 `Workspace: "inherit"`（参见 [../../AGENTS.md](../../AGENTS.md) 第 3 节）。

---

## 6. 波次退出门禁

全部满足以下条件后，Wave 1 契约正式冻结并解锁 [../02_wave2_core_modules/README.md](../02_wave2_core_modules/README.md) 的 4 项并行任务：

1. `core/models.py`、`core/ports.py`、`core/config.py` 零 `astrbot` 导入、零第三方库依赖、依赖方向完全合规。
2. 17 项配置字段在 `_conf_schema.json`、`PluginSettings` 与 `core/config.py` 三处完全对齐，非法脏值与坏 JSON 均能安全降级。
3. 聚合验收命令全部以退出码 `0` 通过：
   ```bash
   uv run pytest tests/test_models.py tests/test_config.py tests/test_architecture_boundaries.py -v
   uv run ruff check .
   uv run ruff format --check .
   uv run pyright
   ```
