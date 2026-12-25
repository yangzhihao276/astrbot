# 子任务书 `T5.2`：27 项配置解析器指纹快路径与缓冲只读 `peek_recent` 扩展

## 1. 任务元信息

- **任务 ID**：`T5.2`
- **所属波次**：Wave 5（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：可并行（与 `T5.3` 文件范围完全互斥；多写并行时须采用工作区隔离）
- **建议子代理角色**：`Config & Buffer Extension Implementer`
- **权威契约与规范引用**：
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（27 项配置类型、合法上下界裁剪、枚举/可选字符串/浮点脏值兜底规则）
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（27 键指纹缓存快路径、`GroupBufferPort.peek_recent` 签名与只读零游标副作用契约）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（纯标准库、依赖方向与单线程同步原子安全边界）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：在 `T5.1` 冻结的契约 `v1.2` 基础上，并行完成两项基础核心模块扩展：
  1. 升级 `core/config.py` 支持全部 **27 项冻结配置键**强类型解析（新增 `_parse_float`、`_parse_enum_str`、`_parse_optional_str`）及 **27 键展开零分配指纹快路径（含 `_FLOAT_TAG` 保护）**，并同步完善 `tests/test_config.py`；
  2. 扩展 `core/buffer.py` 实现 `GroupBufferPort` 新增的只读、零游标副作用方法 `peek_recent(group_key, limit=5)`，并同步完善 `tests/test_buffer.py`。
- **不在范围内**：不创建或修改 `core/followup.py` 与 `tests/test_followup.py`（归并行任务 `T5.3`）；不修改 `core/models.py`、`core/ports.py`、`_conf_schema.json`、`main.py`、`tests/test_architecture_boundaries.py` 或 `tests/test_performance.py`。

---

## 3. 前置依赖

- **阻塞前置**：`T5.1`（[01_contracts_schema_and_boundary_guard.md](./01_contracts_schema_and_boundary_guard.md)）100% 通过验收，`core/models.py`（契约 `v1.2`）、`core/ports.py`（含 `GroupBufferPort.peek_recent`）与 27 项 `_conf_schema.json` 已冻结。
- **最小上下文读取清单**：本任务书、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、`_conf_schema.json`、`core/models.py`、`core/ports.py`、`core/config.py`、`core/buffer.py`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/05_wave5_followup_and_intent_gate/02_config_and_buffer_extensions.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `_conf_schema.json`、`templates/plugin_config.example.json`、`core/models.py`、`core/ports.py`、`core/config.py`、`core/buffer.py`、`tests/test_config.py`、`tests/test_buffer.py`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `core/config.py`
  - `core/buffer.py`
  - `tests/test_config.py`
  - `tests/test_buffer.py`
- **禁止触碰边界**：
  - 严禁修改 `core/models.py`、`core/ports.py`、`core/identity.py`、`core/formatter.py`、`core/prompt_builder.py`、`core/__init__.py`、`main.py`、`_conf_schema.json`、`metadata.yaml`、`pyproject.toml`、`tests/test_architecture_boundaries.py`、`tests/test_models.py`、`docs/*`、`tasks/*`、`templates/*`。
  - 严禁创建或修改 `core/followup.py` 与 `tests/test_followup.py`（与并行子任务 `T5.3` 保持严格文件零重叠）。

---

## 5. 核心交付物与实现要点

1. **`core/config.py`（27 项强类型解析与零分配指纹快路径）**：
   - **冻结键常量同步**：将 `FROZEN_CONFIG_KEYS` 扩充至全部 **27 个冻结键**（与 `_conf_schema.json` 与 `PluginSettings` 顺序/集合完全一致），同步更新 `_FROZEN_KEY_COUNT = 27`；
   - **新增三类专用安全解析辅助函数**（严格对齐 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)）：
     - `_parse_float(...)`：优先拦截 `isinstance(raw, bool)`，支持合法 `int`/`float` 及可解析数字字符串转换，强制检查 `math.isfinite(val)` 拒绝 `NaN`/`inf`/`-inf`，并按契约上下界完成裁剪；非法脏值安全回退默认值；
     - `_parse_enum_str(...)`：仅接受 `str`（`.strip().lower()` 归一化）并校验是否在允许枚举集合内（如 `followup_scope` 限定 `"partner_only"` / `"all"`），脏值安全回退默认枚举值；
     - `_parse_optional_str(...)`：允许 `None`、空串或纯空白安全归一化为 `""`（用于 `followup_intent_provider_id` 等可选字符串项），非空字符串执行 `.strip()`，非 `str` 脏值回退默认值；
   - **完整解析 27 项配置**：覆盖原有 17 项与新增 10 项追问/意图门禁配置（含整数范围裁剪、布尔解析、浮点范围裁剪、枚举校验、可选字符串与排除前缀列表清洗保序去重），任何脏配置均优雅降级、**绝不向外抛出未捕获异常**；
   - **27 键展开零分配指纹快路径（含 `_FLOAT_TAG` 保护）**：
     - 将 `compute_config_fingerprint` 零分配快路径扩展覆盖全部 27 项冻结键，保持高频命中零多余临时列表/字典分配；
     - 实施 `_FLOAT_TAG` 类型区分保护：在指纹序列化时为 `float` 值附带专用类型标签并妥善处理非有限浮点（防止 Python 中 `1 == 1.0`、`True == 1` 导致的指纹误命中，以及 `float("nan") != float("nan")` 导致的缓存永久失效）；
     - 确保 `ConfigSnapshotCache.get_or_parse` 在配置未变时 O(1) 返回同一 `PluginSettings` 实例（零 `json.loads`、零重解析），在任意新增标量、浮点值或排除前缀列表原地修改（如 `.append(...)`）后即时精准失效。
2. **`core/buffer.py`（实现只读零游标副作用 `peek_recent`）**：
   - 完整满足 `core/ports.py` 升级后的 `GroupBufferPort` 协议；
   - 实现 `peek_recent(self, group_key: str, limit: int = 5) -> list[GroupRecord]`：
     - **纯只读、零游标副作用**：绝不读写或推进任何 `(group_key, umo)` 已读游标，绝不修改或消费共享 `deque`，绝不改变群内 `seq`，且查询不存在的 `group_key` 时绝不顺带创建空缓冲桶；
     - **边界参数兜底**：`limit <= 0`、空 `group_key`、目标群不存在或群缓冲为空时立即返回 `[]`；
     - **高效尾部读取与隔离拷贝**：从目标群 `deque` 尾部读取最多 `limit` 条最新 `GroupRecord`（如逆序早停收集再反转或等价切片），返回严格按 `seq` 升序排列的新 `list[GroupRecord]`，外部修改返回值不影响内部状态；
     - 保持纯同步原子方法（无 `await`），完整守住既有 `append_user_message`、`append_bot_reply`、`fetch_delta`、`reset_cursor`、`resize` 与双层 LRU 淘汰行为零回归。
3. **`tests/test_config.py`（27 项配置与指纹快路径测试扩展）**：
   - 更新 `_conf_schema.json` 全量默认注入与 `templates/plugin_config.example.json` 兼容解析测试，校验 27 键 100% 对齐；
   - 全面覆盖 `_parse_float`（`bool` 拦截、`NaN`/`inf`/`-inf` 拦截、越界裁剪、合法字符串与脏字符串）、`_parse_enum_str`（大小写归一化、非法枚举回退）、`_parse_optional_str`（`None`/`""`/空白/非字符串）；
   - 覆盖 27 键指纹快路径与 `_FLOAT_TAG` 保护（验证 `int`/`float`/`bool` 类型边界、`NaN` 缓存稳定性、新增标量修改及排除前缀原地 `.append(...)` 精准失效、命中时零 `json.loads` 调用）。
4. **`tests/test_buffer.py`（`peek_recent` 专项与零副作用测试扩展）**：
   - 覆盖 `peek_recent` 空群/不存在群、`limit <= 0`、`limit` 小于/等于/大于当前条数、用户发言与机器人回复混合顺序（严格 `seq` 升序）、返回值浅隔离不污染内部 `deque`、多群隔离；
   - 重点验证**零游标副作用**：多次调用 `peek_recent` 前后，同群已读用户与未读用户的 `fetch_delta` 游标位置与增量结果完全一致，且不会为不存在的 `group_key` 创建内部群条目。

---

## 6. 红线检查项

- **依赖方向红线**：`core/config.py` 仅允许导入 Python 标准库与 `core.models`；`core/buffer.py` 仅允许导入 Python 标准库、`core.models` 与 `core.ports`；严禁导入 `astrbot.*`、第三方库或其他 `core.*` 模块（含 `core.followup`）。
- **零游标副作用红线**：`peek_recent` 必须严格只读，绝不允许修改任何群游标、群 `seq` 或群 LRU 桶数据。
- **异常隔离与热生效无陈旧缓存**：脏配置绝不导致 `parse_plugin_settings` 抛异常；`ConfigSnapshotCache` 不得因对象原地修改或 `int`/`float`/`bool` 相等性陷阱产生陈旧快照。
- **强制脱敏**：严禁在源码或测试夹具中构造 32 位十六进制字符串、真实个人昵称/人设名、真实群号或硬编码宿主绝对路径，统一使用语义化测试 ID（如 `"test_partner_uid_1"`）与标准占位符（`<GROUP_ID_A>`、`<FAST_INTENT_PROVIDER_ID>`）。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_config.py tests/test_buffer.py tests/test_models.py tests/test_architecture_boundaries.py -v
uv run ruff check core/config.py core/buffer.py tests/test_config.py tests/test_buffer.py
uv run ruff format --check core/config.py core/buffer.py tests/test_config.py tests/test_buffer.py
uv run pyright core/config.py core/buffer.py tests/test_config.py tests/test_buffer.py
```

- **必须覆盖的核心测试场景清单**：
  1. `_conf_schema.json` 27 项默认值全量解析与 `PluginSettings()` 完全一致，且 `FROZEN_CONFIG_KEYS` 长度为 27；
  2. `_parse_float` / `_parse_enum_str` / `_parse_optional_str` 全合法、越界、特殊值（`bool`、`NaN`、`inf`、大小写、空白、`None`）与脏类型降级；
  3. 27 键指纹快路径与 `_FLOAT_TAG` 区分保护（含标量、浮点、排除前缀列表原地修改失效与命中零 `json.loads`）；
  4. `GroupRingBuffer.peek_recent` 空群/非法 `limit`/正常截断/多群隔离/混合记录升序/返回值隔离，以及前后对比验证**零游标副作用**；
  5. 既有 17 项配置与环形缓冲全部单测、`tests/test_architecture_boundaries.py` 100% 回归通过。
- **通过标准**：上述 4 条命令退出码全为 `0`；`pytest` 0 Failed / 0 Error / 0 Skipped，`ruff` 与 `pyright` 均为 0 Error、0 Warning。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际修改的文件清单（`core/config.py`、`core/buffer.py`、`tests/test_config.py`、`tests/test_buffer.py`）及 27 键解析、`_FLOAT_TAG` 指纹快路径与 `peek_recent` 实现摘要；
2. 4 条本地离线验收命令的完整结果与用例统计；
3. 红线检查项自检结论（依赖边界合规、零游标副作用、脏配置无异常、强制脱敏通过、未触碰 `T5.3` 及其他越界文件）；
4. 如遇到与 `T5.1` 冻结的 `core/models.py` / `core/ports.py` 签名冲突，禁止私自修改上游契约并立即上报主会话。
