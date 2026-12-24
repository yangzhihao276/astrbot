# Wave 0：基础骨架与门禁就绪（`00_wave0_foundation/`）

> **上级索引**：[../README.md](../README.md)  
> **波次性质**：强串行基础门禁（本波次未 100% 通过前，禁止启动 Wave 1 及任何领域源码编写）

---

## 1. 波次目标

在编写任何核心业务代码之前，一次性建立 `astrbot_plugin_group_awareness` 的插件元信息、17 项脱敏 WebUI 配置 Schema、Python 3.11+ 本地 `uv` 质量工具链，以及可自动拦截违规依赖与敏感信息泄露的 AST 架构守卫测试，使后续所有波次都运行在自动化红线保护之下。

---

## 2. 前置解锁条件

- 项目蓝图文档（`docs/01_*` ~ `docs/05_*`）、协作规范（[../../AGENTS.md](../../AGENTS.md)）与脱敏部署模板已完成冻结。
- 本地环境具备 Python 3.11+ 与 `uv` 工具链。

---

## 3. 权威契约引用

- 架构选型与依赖边界：[../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)
- 数据模型与 17 项配置契约：[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)
- 波次研发与本地门禁手册：[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)
- AI 协作与验收规范：[../../AGENTS.md](../../AGENTS.md)

---

## 4. 子任务列表

| 任务 ID | 子任务书 | 执行方式 | 核心交付物 | 前置依赖 |
|---|---|---|---|---|
| `T0.1` | [01_plugin_metadata_and_conf_schema.md](./01_plugin_metadata_and_conf_schema.md) | 强串行门禁 | `metadata.yaml`、`_conf_schema.json` | 蓝图冻结 |
| `T0.2` | [02_tooling_and_boundary_guard.md](./02_tooling_and_boundary_guard.md) | 强串行门禁 | `pyproject.toml`、`core/__init__.py`、`tests/__init__.py`、`tests/test_architecture_boundaries.py` | `T0.1` |

---

## 5. 并发策略

- 尽管 `T0.1` 与 `T0.2` 修改的文件互不重叠，但推荐按 **`T0.1 → T0.2` 串行推进**，使 `T0.2` 的自动化边界与脱敏守卫测试在首次运行时即可对 `T0.1` 产出的 `metadata.yaml` 和 `_conf_schema.json` 执行完整断言校验。
- 单任务串行执行时沿用默认 `Workspace: "inherit"`（参见 [../../AGENTS.md](../../AGENTS.md) 第 3 节）。

---

## 6. 波次退出门禁

全部满足以下条件后，Wave 0 关闭并解锁 [../01_wave1_contracts/README.md](../01_wave1_contracts/README.md)：

1. `metadata.yaml` 与 `_conf_schema.json` 合法解析，17 项配置键、类型与默认值完全对齐 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)，零真实 OpenID/昵称/路径。
2. `pyproject.toml` 声明 Python 3.11+、运行态零第三方依赖，`dev` 组含 `pytest`、`ruff`、`pyright` 且可离线运行。
3. 聚合验收命令全部以退出码 `0` 通过：
   ```bash
   uv run pytest tests/test_architecture_boundaries.py -v
   uv run ruff check .
   uv run ruff format --check .
   uv run pyright
   ```
