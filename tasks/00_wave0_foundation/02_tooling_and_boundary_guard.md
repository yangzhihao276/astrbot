# 子任务书 `T0.2`：本地工具链配置与 AST 架构边界/脱敏守卫

## 1. 任务元信息

- **任务 ID**：`T0.2`
- **所属波次**：Wave 0（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（完成后决定 Wave 0 退出门禁是否通过）
- **建议子代理角色**：`Tooling & Guardrail Implementer`
- **权威契约与规范引用**：
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（分层依赖红线、零第三方运行态依赖与边界规则）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（17 项配置键与脱敏规范）
  - [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)（本地质量工具链与门禁命令）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：配置 `pyproject.toml` 建立 Python 3.11+ 的 `uv` 离线质量检查环境（运行态零第三方依赖，dev 组含 `pytest`、`ruff`、`pyright`），初始化 `core/` 与 `tests/` 空包，并实现基于 AST 与正则扫描的 `tests/test_architecture_boundaries.py`，在编码期自动化守护依赖方向、宿主隔离与脱敏红线。
- **不在范围内**：不编写任何领域模型、配置解析、业务逻辑或 `main.py` 实现；不向运行态添加第三方依赖。

---

## 3. 前置依赖

- **阻塞前置**：`T0.1`（[01_plugin_metadata_and_conf_schema.md](./01_plugin_metadata_and_conf_schema.md)）已通过验收，确保 `metadata.yaml` 与 `_conf_schema.json` 已就位并可供边界/脱敏守卫测试即时扫描。
- **最小上下文读取清单**：本任务书、[../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md) 以及 `metadata.yaml`、`_conf_schema.json`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/00_wave0_foundation/02_tooling_and_boundary_guard.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/05_wave_development_handbook.md`
  - `metadata.yaml`、`_conf_schema.json`、`.gitignore`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `pyproject.toml`
  - `core/__init__.py`
  - `tests/__init__.py`
  - `tests/test_architecture_boundaries.py`
- **禁止触碰边界**：
  - 严禁修改 `metadata.yaml`、`_conf_schema.json`、`docs/*`、`tasks/*`、`templates/*`、`README.md`。
  - 严禁提前创建 `core/models.py`、`core/ports.py`、`main.py` 等后续波次文件。
  - 若 `uv` 生成本地锁文件且项目 `.gitignore` 约定不入库，严禁将锁文件或 `.venv` 纳入提交。

---

## 5. 核心交付物与实现要点

1. **`pyproject.toml`**：
   - 项目元信息：`name = "astrbot-plugin-group-awareness"`，`requires-python = ">=3.11"`，`dependencies = []`（**运行态零第三方依赖**）。
   - 开发依赖组（`[dependency-groups]` `dev` 或契约规定分组）：仅引入轻量本地质量工具 `pytest`、`ruff`、`pyright`（具体版本约束按 [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md) 对齐）。
   - 工具配置块：
     - `[tool.pytest.ini_options]`：`testpaths = ["tests"]`、`pythonpath = ["."]`；
     - `[tool.ruff]`：`target-version = "py311"`、行宽与规则集（含基础语法、导入排序、未使用变量、潜在 Bug 检查）；
     - `[tool.pyright]`：`pythonVersion = "3.11"`、合理类型检查级别、对 `core/` 启用严格检查并对 `main.py` 的可选宿主导入留出合理配置。
2. **`core/__init__.py` 与 `tests/__init__.py`**：
   - 纯净包声明文件，仅包含简洁模块 docstring；不在 `core/__init__.py` 中导入任何 `astrbot` 模块或制造循环依赖风险。
3. **`tests/test_architecture_boundaries.py`**（AST 架构边界与脱敏守卫）：
   - **依赖边界守卫（AST 静态解析）**：
     - 扫描 `core/*.py` 全部 `Import` / `ImportFrom` 节点，断言**严禁导入 `astrbot`** 或任何非 Python 标准库（`sys.stdlib_module_names`）的第三方包；
     - 校验 `core/` 内部依赖方向矩阵（对齐 [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)）：`core/models.py` 零内部依赖、`core/ports.py` 仅允许依赖 `core.models`、`core/config.py` 仅允许依赖 `core.models`、Wave 2 模块（`identity` / `buffer` / `formatter` / `prompt_builder`）彼此之间禁止相互导入且仅允许依赖 `core.models` 与 `core.ports`；
     - 扫描 `main.py`（若已存在），断言禁止调用 `stop_event`，禁止硬编码写入或修改 `cmd_config.json` / `begin_dialogs`。
   - **脱敏与仓库安全守卫**：
     - 扫描仓库内代码、测试、配置文件（`*.py`、`metadata.yaml`、`_conf_schema.json`、`README.md`、`docs/*.md`、`tasks/**/*.md`、`templates/*.md`），拦截任何 32 位十六进制字符串字面量（对齐 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 第 6 节：全仓含测试夹具均禁止构造 32 位纯十六进制字符串，测试夹具统一使用语义化测试 ID，如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`）以及硬编码主机绝对路径前缀（如系统根目录下的 `opt`/`root`/`home` 真实部署路径，统一要求使用 `<ASTRBOT_PLUGINS_DIR>` 占位符）；
     - 校验 `metadata.yaml` 与 `_conf_schema.json` 存在、合法且 17 项配置默认值为脱敏空值（`partner_ids == []`、`user_profiles_json == "{}"`、`bot_display_name == "助手"`）。
   - **渐进兼容**：在 Wave 0 阶段当 `core/models.py`、`main.py` 等文件尚未创建时，对应遍历逻辑自然跳过不存在的文件而非误报失败，待后续波次新增文件后自动生效守护。

---

## 6. 红线检查项

- **零第三方运行态依赖**：`pyproject.toml` 的 `dependencies` 必须为空列表 `[]`。
- **单向无环依赖**：`tests/test_architecture_boundaries.py` 本身仅使用标准库与 `pytest`，不依赖任何未实现业务模块。
- **脱敏零遗漏**：守卫测试不得在正则黑名单中硬编码真实个人敏感字符串（应使用通用模式匹配，如 32 位十六进制字面量与主机绝对路径正则），避免守卫代码自身泄露敏感词。
- **离线闭环**：所有检查均纯本地运行，不访问外部 API 或真实 AstrBot 运行时。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_architecture_boundaries.py -v
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

- **必须覆盖的核心测试场景清单**：
  1. `core/*.py` AST 扫描：无 `astrbot` 导入、无第三方库导入、无违规内部跨模块导入（包含负例辅助函数单测，验证 AST 校验器对违规 `import astrbot` 或 `core.formatter` 导入 `core.identity` 能准确报错拦截）；
  2. `main.py` 禁令校验器负例单测：验证出现 `event.stop_event()` 调用能被 AST 校验器捕获；
  3. 脱敏扫描器测试：当前仓库扫描 0 命中；常规测试夹具严格使用语义化测试 ID（如 `"test_partner_uid_1"`），并仅在脱敏扫描器自身的负例单测中通过运行时动态拼装的临时待检文本验证拦截器能准确捕获 32 位十六进制字符串与主机绝对路径前缀；
  4. `metadata.yaml` 与 `_conf_schema.json` 合法性及 17 项脱敏默认值校验；
  5. `pyproject.toml` 运行态 `dependencies == []` 断言。
- **通过标准**：上述 4 条命令全部退出码为 `0`；`pytest` 100% 通过（0 Failed / 0 Error / 0 Skipped），`ruff` 与 `pyright` 均为 0 Error、0 Warning。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`pyproject.toml`、`core/__init__.py`、`tests/__init__.py`、`tests/test_architecture_boundaries.py`）及守卫规则摘要；
2. 4 条本地离线验收命令的完整执行结果与统计（测试用例数、通过数、静态检查退出码）；
3. 红线检查项自检结论（零运行态第三方依赖、守卫无敏感词硬编码、Wave 0 退出门禁满足情况）；
4. 如遇到 `uv` 环境或 `pyright` 配置兼容性问题，如实报告并给出最小化修复建议。
