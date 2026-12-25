# 子任务书 `T5.1`：冻结契约 v1.2 模型、端口、27 项 Schema 与架构边界守卫

## 1. 任务元信息

- **任务 ID**：`T5.1`
- **所属波次**：Wave 5（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行底座（完成后解锁 `T5.2` 与 `T5.3` 并行实施）
- **建议子代理角色**：`Contract v1.2 & Guardrail Implementer`
- **权威契约与规范引用**：
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（v1.2 数据模型、27 项配置 Schema、4 个新增不可变 DTO 与版本元信息契约）
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（`GroupBufferPort.peek_recent` 与 `FollowupTrackerPort` 端口签名契约）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（`core.followup` 依赖边界矩阵与非侵入红线）
  - [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)（Wave 5 门禁要求与脱敏规范）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：作为 Wave 5 的强串行契约底座，将插件发布元数据升级至 `v0.2.0`、将 `_conf_schema.json` 与 `templates/plugin_config.example.json` 扩展至 27 项脱敏配置、将 `core/models.py` 与 `core/ports.py` 冻结至契约 `v1.2`（新增 10 项 `PluginSettings` 字段、派生前缀索引、4 个不可变 `slots` DTO、只读 `peek_recent` 与 `FollowupTrackerPort`），并同步升级 `tests/test_architecture_boundaries.py` 与 `tests/test_models.py`，为后续 `T5.2 ∥ T5.3` 并行实施锁定清晰边界。
- **不在范围内**：不修改 `core/config.py` 与 `core/buffer.py`（归 `T5.2`）；不创建 `core/followup.py`（归 `T5.3`）；不修改 `main.py` 与 `tests/test_main_integration.py`（归 `T5.4`）；不修改 `tests/test_performance.py`、`README.md` 与 `templates/deployment_handover.example.md`（归 `T5.5`）。

---

## 3. 前置依赖

- **阻塞前置**：
  - Wave 4（[../04_wave4_release_readiness/README.md](../04_wave4_release_readiness/README.md)）退出门禁 100% 通过，`v0.1.0` 基线全绿；
  - `docs/` 权威契约文档（`01` ~ `05`）已升级并冻结至契约 `v1.2`。
- **最小上下文读取清单**：本任务书、[../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 以及待升级的 8 个目标文件。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/05_wave5_followup_and_intent_gate/01_contracts_schema_and_boundary_guard.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `docs/05_wave_development_handbook.md`
  - `metadata.yaml`、`pyproject.toml`、`_conf_schema.json`、`templates/plugin_config.example.json`、`core/models.py`、`core/ports.py`、`tests/test_architecture_boundaries.py`、`tests/test_models.py`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `metadata.yaml`
  - `pyproject.toml`
  - `_conf_schema.json`
  - `templates/plugin_config.example.json`
  - `core/models.py`
  - `core/ports.py`
  - `tests/test_architecture_boundaries.py`
  - `tests/test_models.py`
- **禁止触碰边界**：
  - 严禁修改 `core/config.py`、`core/buffer.py`、`core/identity.py`、`core/formatter.py`、`core/prompt_builder.py`、`core/__init__.py`、`main.py`、`README.md`、`templates/deployment_handover.example.md`、`docs/*`、`tasks/*`。
  - 严禁提前创建 `core/followup.py`、`tests/test_followup.py` 或修改 `tests/test_config.py`、`tests/test_buffer.py`、`tests/test_main_integration.py`、`tests/test_performance.py`。
  - 严禁向 `pyproject.toml` 的运行态 `dependencies` 引入任何第三方依赖。

---

## 5. 核心交付物与实现要点

1. **`metadata.yaml` 与 `pyproject.toml`（版本升级至 `v0.2.0`）**：
   - `metadata.yaml`：将 `version` 更新为 `v0.2.0`，按 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 同步刷新 `desc`/`help` 文案（准确涵盖群聊共享视野、身份强识别、自然追问粘性窗口与可选轻量 LLM 意图门禁），严禁使用 Tab 缩进；
   - `pyproject.toml`：将 `project.version` 更新为 `"0.2.0"`，确保 `project.dependencies = []`（运行态零第三方依赖）。
2. **`_conf_schema.json`（扩充至 27 项冻结配置）**：
   - 完整保留原有 17 项配置键及脱敏默认值，按 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 精确新增 **10 项追问与意图门禁配置键**（总计 27 项，严禁擅自增删或改名）；
   - 重点核对以下关键 WebUI Schema 属性：
     - `followup_enable` 默认值必须为 `false`，确保升级零侵入、向后兼容；
     - `followup_scope` 必须声明 `"options": ["partner_only", "all"]`，默认值以契约事实源为准；
     - `followup_intent_provider_id` 必须声明 `"_special": "select_provider"` 以支持 AstrBot WebUI 下拉直选模型，默认值为 `""`，其说明/提示中的脱敏示例统一使用 `<FAST_INTENT_PROVIDER_ID>`；
     - 其余新增追问窗口、轮次、排除前缀、最短字符/过滤、意图门禁开关、超时与上下文条数等项的 `type`、`default`、`description`、`hint` 均与 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 100% 一致。
3. **`templates/plugin_config.example.json`（27 项脱敏示例配置）**：
   - 同步扩充至与 `_conf_schema.json` 完全一致的 **27 个配置键**，合法 JSON 格式；
   - 所有需运维者填写的占位值严格脱敏（如 `<PARTNER_OPENID>`、`<KNOWN_USER_1_OPENID>`、`<FAST_INTENT_PROVIDER_ID>`），严禁出现任何真实或疑似 32 位十六进制字符串。
4. **`core/models.py`（冻结契约 `v1.2` 与 4 个新增 `slots` DTO）**：
   - 仅使用 Python 3.11+ 标准库，**零内部依赖、零第三方依赖**；
   - 将 `CONTRACT_VERSION: Final[str]` 升级为 `"1.2"`；
   - 新增类型别名 `FollowupScopeType = Literal["partner_only", "all"]`；
   - 扩展 `PluginSettings`（`@dataclass(frozen=True, slots=True)`）：
     - 新增与 `_conf_schema.json` 一一对应的 **10 项不可变配置字段**（集合类型保持 `tuple[str, ...]` 等不可变容器，默认值与 `_conf_schema.json` 脱敏默认值完全对齐）；
     - 新增派生预处理字段 `followup_exclude_prefixes_lower: tuple[str, ...] = field(init=False, repr=False, compare=False)`，在 `__post_init__` 中通过 `object.__setattr__` 一次预计算小写化元组，避免追问判定热路径重复 `.lower()`；
   - 新增 **4 个不可变 `slots` DTO**（全部强制 `@dataclass(frozen=True, slots=True)`，字段名、类型标注与默认值严格对齐 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)）：
     - `FollowupState`；
     - `FollowupCandidateInput`；
     - `FollowupDecision`；
     - `IntentGateDecision`。
5. **`core/ports.py`（跨边界协议 `v1.2` 扩展）**：
   - 仅允许依赖 Python 标准库与 `core.models`；
   - 扩展 `GroupBufferPort`：新增只读、零游标副作用的 `peek_recent(self, group_key: str, limit: int = 5) -> list[GroupRecord]` 协议方法（精确签名与 docstring 语义对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）；
   - 新增 `FollowupTrackerPort` 协议：完整抽象自然追问粘性状态追踪器接口（包括 `mark_bot_replied`、状态查询、轮次推进与单用户/群状态清理等方法，方法名与签名严格对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）；
   - 保持 `TextPartLike` 禁止 `@runtime_checkable` 红线不变。
6. **`tests/test_architecture_boundaries.py`（AST 边界与 Schema 守卫升级）**：
   - 将 `core.followup` 纳入 `CORE_ALLOWED_INTERNAL_IMPORTS`（严格限定仅允许依赖 `core.models` 与 `core.ports`，严禁导入 `astrbot.*`、第三方库或其他 `core.*` 业务模块），并保持文件尚未创建时的渐进兼容不误报；
   - 将 `EXPECTED_CONF_SCHEMA_SPEC` 扩充至全部 **27 键**（同步校验 `followup_scope` 的 `"options": ["partner_only", "all"]`、`followup_intent_provider_id` 的 `"_special": "select_provider"` 及全部脱敏默认值）；
   - 将 `metadata.yaml` 版本断言更新为 `"v0.2.0"`（并核验 `pyproject.toml` 为 `"0.2.0"` 及 `dependencies == []`）；
   - 确保脱敏扫描持续覆盖全仓代码、文档、任务书及 `templates/plugin_config.example.json`。
7. **`tests/test_models.py`（契约 `v1.2` 单元测试扩展）**：
   - 更新 `CONTRACT_VERSION == "1.2"` 断言；
   - 校验 `PluginSettings` 新增 10 字段默认值、不可变性及 `followup_exclude_prefixes_lower` 派生小写元组（且不参与 `repr`/`==` 比较）；
   - 校验 `FollowupState`、`FollowupCandidateInput`、`FollowupDecision`、`IntentGateDecision` 四个新增 DTO 均具备 `__slots__`、无 `__dict__` 且就地修改抛 `FrozenInstanceError`；
   - 校验 `GroupBufferPort`（含 `peek_recent`）与 `FollowupTrackerPort` 的静态类型协议兼容性。

---

## 6. 红线检查项

- **依赖方向红线**：`core/models.py` 禁止导入任何 `core.*`、`astrbot.*` 或第三方模块；`core/ports.py` 仅允许导入标准库与 `core.models`。
- **契约唯一事实源纪律**：27 项配置键名、类型、默认值、4 个 DTO 字段与 `FollowupTrackerPort` 方法签名必须与 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 和 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 100% 一致；如发现文档间存在歧义，立即停止猜测并上报主会话。
- **强制脱敏**：严禁在任何配置、示例模板、模型默认值或测试夹具中出现或构造 32 位十六进制字符串、真实个人昵称/人设名、真实群号或硬编码宿主绝对路径；示例占位符统一采用 `<PARTNER_OPENID>`、`<FAST_INTENT_PROVIDER_ID>` 等标准占位符，测试夹具统一使用语义化测试 ID（如 `"test_partner_uid_1"`）。
- **零运行态第三方依赖**：`pyproject.toml` 的 `dependencies` 必须保持为空列表 `[]`。

---

## 7. 本地离线验收命令与通过标准

> 说明：`core/config.py`、`core/buffer.py` 及 `tests/test_performance.py` 将在下游 `T5.2` 与 `T5.5` 中同步升级，因此 `T5.1` 聚焦验收本任务改动范围内的单测、架构边界守卫与静态检查，确保契约底座 100% 洁净通过后解锁 `T5.2 ∥ T5.3`。

```bash
# 1. 运行模型单测与架构边界/27 项 Schema/脱敏守卫测试
uv run pytest tests/test_models.py tests/test_architecture_boundaries.py -v

# 2. 对本任务修改的源码与测试执行 Lint、格式与静态类型检查
uv run ruff check core/models.py core/ports.py tests/test_models.py tests/test_architecture_boundaries.py
uv run ruff format --check core/models.py core/ports.py tests/test_models.py tests/test_architecture_boundaries.py
uv run pyright core/models.py core/ports.py tests/test_models.py tests/test_architecture_boundaries.py

# 3. 核验 metadata.yaml / pyproject.toml / _conf_schema.json / templates/plugin_config.example.json 版本与 27 键一致性及脱敏
python3 - <<'PY'
import json, re, tomllib
from pathlib import Path

pyproject = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
assert pyproject["project"]["version"] == "0.2.0"
assert pyproject["project"]["dependencies"] == []

meta_raw = Path("metadata.yaml").read_text(encoding="utf-8")
assert "\t" not in meta_raw
assert "version: v0.2.0" in meta_raw or 'version: "v0.2.0"' in meta_raw

schema = json.loads(Path("_conf_schema.json").read_text(encoding="utf-8"))
assert len(schema) == 27, f"期望 27 项配置，实际 {len(schema)}"
assert schema["followup_scope"].get("options") == ["partner_only", "all"]
assert schema["followup_intent_provider_id"].get("_special") == "select_provider"
assert "<FAST_INTENT_PROVIDER_ID>" in json.dumps(schema["followup_intent_provider_id"], ensure_ascii=False)

example = json.loads(Path("templates/plugin_config.example.json").read_text(encoding="utf-8"))
assert set(example.keys()) == set(schema.keys()), "plugin_config.example.json 与 _conf_schema.json 键不一致"

host_path_re = re.compile(r"/(?:" + "opt|root|home|Users" + r")/")
for rel in ("metadata.yaml", "pyproject.toml", "_conf_schema.json", "templates/plugin_config.example.json"):
    text = Path(rel).read_text(encoding="utf-8")
    assert not re.search(r"\b[0-9A-Fa-f]{32}\b", text), f"检测到 32 位十六进制字符串: {rel}"
    assert not host_path_re.search(text), f"检测到硬编码宿主绝对路径: {rel}"
print("OK: T5.1 metadata, pyproject, 27-key schema & example config verified")
PY
```

- **必须覆盖的核心验收检查点**：
  1. `metadata.yaml` 为 `v0.2.0`、`pyproject.toml` 为 `"0.2.0"` 且运行态零依赖；
  2. `_conf_schema.json` 与 `templates/plugin_config.example.json` 恰好对齐全部 27 项配置键，含 `followup_scope.options`、`followup_intent_provider_id._special` 与 `<FAST_INTENT_PROVIDER_ID>` 脱敏示例；
  3. `core/models.py` 导出 `CONTRACT_VERSION == "1.2"`、`FollowupScopeType`、`PluginSettings`（含 10 新字段与 `followup_exclude_prefixes_lower`）及 4 个不可变 `slots` DTO；
  4. `core/ports.py` 导出扩展后的 `GroupBufferPort.peek_recent` 与 `FollowupTrackerPort`；
  5. `tests/test_architecture_boundaries.py` 将 `core.followup` 纳入依赖矩阵、`EXPECTED_CONF_SCHEMA_SPEC` 扩至 27 键并更新版本断言为 `"v0.2.0"`，全部断言 100% 通过。
- **通过标准**：上述全部命令退出码为 `0`；`pytest` 0 Failed / 0 Error / 0 Skipped，`ruff` 与 `pyright` 均为 0 Error、0 Warning。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际修改的 8 个文件清单、27 项配置键变更摘要与新增 DTO/Protocol 符号清单；
2. 全部本地离线验收命令的执行结果与用例统计；
3. 红线检查项逐条自检结论（契约 `v1.2` 一致性、零 `astrbot` / 第三方依赖、强制脱敏通过、未越界触碰 `T5.2` ~ `T5.5` 文件）；
4. 如发现设计文档间存在任何字段名、类型或默认值歧义，暂停猜测并明确列出交由主会话裁决。
