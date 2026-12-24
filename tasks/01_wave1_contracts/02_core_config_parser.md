# 子任务书 `T1.2`：强类型配置解析器与群过滤辅助函数

## 1. 任务元信息

- **任务 ID**：`T1.2`
- **所属波次**：Wave 1（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（完成后决定 Wave 1 退出门禁，解锁 Wave 2 并行实施）
- **建议子代理角色**：`Config Contract Implementer`
- **权威契约与规范引用**：
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（17 项配置键、范围上下界、脏值兜底与 `user_profiles_json` 解析规则）
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（配置解析函数与群白/黑名单判定函数签名）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（依赖方向与热生效原则）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：实现纯标准库的 `core/config.py`，将 AstrBot WebUI 传入的 `AstrBotConfig`（按 `Mapping[str, Any]` 鸭子类型兼容）或普通 `dict` 安全解析为强类型 `PluginSettings`，覆盖 17 项配置的合法范围裁剪、非法 `user_profiles_json` 降级以及群白/黑名单匹配辅助函数，并配套 `tests/test_config.py`。
- **不在范围内**：不导入 `astrbot.api.AstrBotConfig` 具体类；不读取磁盘配置文件或修改宿主 `cmd_config.json`；不实现身份解析或群缓冲逻辑。

---

## 3. 前置依赖

- **阻塞前置**：`T1.1`（[01_core_models_and_ports.md](./01_core_models_and_ports.md)）100% 通过验收，确保 `core/models.py` 中的 `PluginSettings` 与相关模型已冻结。
- **最小上下文读取清单**：本任务书、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、`core/models.py`、`_conf_schema.json`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/01_wave1_contracts/02_core_config_parser.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `_conf_schema.json`、`core/models.py`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `core/config.py`
  - `tests/test_config.py`
- **禁止触碰边界**：
  - 严禁修改 `core/models.py`、`core/ports.py`、`_conf_schema.json`、`metadata.yaml`、`tests/test_architecture_boundaries.py`、`docs/*`、`tasks/*`。
  - 严禁提前创建 Wave 2 模块或 `main.py`。

---

## 5. 核心交付物与实现要点

1. **`core/config.py`**：
   - **入口解析函数 `parse_plugin_settings(raw_config: Mapping[str, Any] | None) -> PluginSettings`**（严格对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）：
     - 兼容 `AstrBotConfig` 实例（映射协议鸭子类型）、普通 `dict` 与 `None`；缺失键一律回退契约默认值。
     - 覆盖全部 **17 项冻结配置键** 的强类型转换：
       - `bool` 字段（含 `enabled`、`record_bot_replies`、`strip_builtin_group_context`、`inject_identity_reminder`、`inject_identity_in_private`）：正确处理布尔及忽略大小写的 `"true"/"1"/"yes"`、`"false"/"0"/"no"`，其余脏值回退默认；
       - `int` 字段（`buffer_max_size`、`max_inject_messages`、`initial_inject_messages`、`max_chars_per_message`）：先拦截 `isinstance(raw, bool)` 防止误当 `int`，拒绝非法字符串/浮点/`None`，并按 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 的合法上下界完成级联裁剪（`buffer_max_size ∈ [10, 500]`、`max_inject_messages ∈ [1, buffer_max_size]`、`initial_inject_messages ∈ [1, max_inject_messages]`、`max_chars_per_message ∈ [20, 2000]`）；
       - `str` 字段（`bot_display_name`、`partner_label`、`partner_hint`、`member_hint`）：仅接受 `str` 并 `.strip()`，非字符串或空串回退契约默认值；
       - `list` 字段（`partner_ids`、`group_whitelist`、`group_blacklist`）：接受 `list`/`tuple`/`set`，过滤非 `str` 与空白项并保序去重，输出不可变 `tuple[str, ...]`。
     - **非法 `user_profiles_json` 优雅降级**：
       - 支持 JSON 字符串及已预解析的 `Mapping`，最终包装为 `MappingProxyType[str, UserProfile]`；
       - 遇空字符串、语法错误 JSON、顶层非对象、单个条目值非 `Mapping`、空 `user_id` 键或 `alias`/`note` 均为空时，安全跳过脏项或整体降级为空只读映射，通过标准库 `logging` 记录脱敏告警，**绝不抛出未捕获异常**。
   - **指纹快照缓存 `compute_config_fingerprint` 与 `ConfigSnapshotCache`**（v1.1 高性能热生效，严格对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）：
     - `compute_config_fingerprint(raw_config: Mapping[str, Any] | None) -> tuple[object, ...]`：按固定键序抽取 17 项原始配置的可哈希指纹（标量直接纳入、可迭代 `list`/`set` 转为不可变 `tuple`、`Mapping` 项确定性快照化），准确感知 WebUI 标量修改、**原地 `list` 变更（如 `list.append(...)`）**以及 `user_profiles_json` 文本/字典变更；
     - `ConfigSnapshotCache` 提供 `get_or_parse(raw: Mapping[str, Any] | None) -> tuple[PluginSettings, bool]`：返回 `(settings, changed)`；指纹未变化时直接 O(1) 返回缓存的不可变 `PluginSettings` 与 `changed=False`（**零 `json.loads`、零重解析开销**）；指纹变化或首次调用时执行 `parse_plugin_settings(raw)` 更新缓存并返回 `(new_settings, True)`。
   - **群白/黑名单匹配辅助函数 `is_group_enabled(settings: PluginSettings, platform_id: str, group_id: str) -> bool`**（严格对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）：
     - **O(1) 空名单短路与 `frozenset` 查表**：
       1. 插件总开关 `not settings.enabled` 或 `gid = group_id.strip()` 为空时直接返回 `False`；
       2. **空名单 O(1) 快径**：当 `not settings.group_blacklist_set and not settings.group_whitelist_set` 时，**直接返回 `True` 并完全跳过 `make_group_key` 字符串拼接**；
       3. 非空时才按需构造 `gkey = make_group_key(platform_id, gid)`，优先在 O(1) `settings.group_blacklist_set` 中检查 `gid` / `gkey`（黑名单最高优先级，命中返回 `False`）；
       4. 若 `settings.group_whitelist_set` 为空则返回 `True`，否则仅当 `gid` 或 `gkey` 命中 `settings.group_whitelist_set` 返回 `True`。
2. **`tests/test_config.py`**：
   - 验证全部 17 项配置键与 `_conf_schema.json` 一致性（包括从 `_conf_schema.json` 提取默认字典喂给解析器时完全还原默认 `PluginSettings`）。
   - 覆盖正常值、缺省值、越界裁剪、脏类型兜底、多种非法 `user_profiles_json` 降级、指纹缓存命中与各类变更失效（含原地 `list.append`）、空名单 O(1) 短路及白/黑名单组合判定、类 `AstrBotConfig` 自定义 `Mapping` 鸭子类型兼容。

---

## 6. 红线检查项

- **依赖方向红线**：`core/config.py` 仅允许导入 Python 标准库与 `core.models`，严禁导入 `astrbot.*` 或其他 `core.*` 模块。
- **异常隔离**：任何脏配置（包括恶意类型或损坏 JSON）均不得导致 `parse_plugin_settings` 崩溃抛异常。
- **强制脱敏**：解析逻辑、默认值与测试样例严禁出现或构造 32 位十六进制 OpenID、真实个人昵称/人设名或真实群号；测试夹具统一使用语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`）与标准占位群号（`<GROUP_ID_A>`、`<GROUP_ID_B>`）。
- **热生效与零陈旧缓存**：`parse_plugin_settings` 保持纯无状态转换；`ConfigSnapshotCache` 为实例级指纹缓存，严禁因对象引用复用（如原地修改列表）产生陈旧快照，确保每次 WebUI 修改后即时失效并生效。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_config.py tests/test_models.py tests/test_architecture_boundaries.py -v
uv run ruff check core/ tests/
uv run ruff format --check core/ tests/
uv run pyright core/ tests/
```

- **必须覆盖的核心测试场景清单**：
  1. `_conf_schema.json` 17 项默认值全量注入解析，输出与 `PluginSettings()` 完全一致且脱敏；
  2. `raw_config=None`、空 dict `{}` 及自定义 `Mapping`（模拟 `AstrBotConfig`）均可正常解析；
  3. 数值裁剪边界：负数、`0`、极小值、极大值、布尔值误传（`True`/`False`）、不可解析字符串均按契约下界/上界或默认值安全处理；
  4. `user_profiles_json` 异常降级：非法 JSON 语法、JSON 数组 `"[1,2]"`、条目值非对象 `{"id": "bad"}`、缺失 `alias`/`note`、空白键跳过且保留其余合法条目；
  5. 列表清洗：`partner_ids` / 白黑名单去首尾空白、去重、过滤空元素、忽略非有效元素；
  6. 指纹缓存命中与精确失效（`compute_config_fingerprint` & `ConfigSnapshotCache`）：连续相同配置返回同一 `PluginSettings` 实例且 `changed=False`（通过 spy/monkeypatch 验证未重复调用 `json.loads`）；标量修改、**原地 `raw["partner_ids"].append(...)` 修改**与 `user_profiles_json` 修改均精准触发失效并返回 `changed=True`；
  7. `is_group_enabled` 空名单 O(1) 短路与白/黑名单组合：`enabled=False`、空 `group_id`、全空默认放行（验证未调用 `make_group_key` 拼接）、仅白名单命中/未命中、仅黑名单拦截/放行、白黑双命中时黑名单优先（基于 `frozenset` 查表）。
- **通过标准**：上述 4 条命令全部退出码 `0`；`pytest` 100% 通过（0 Failed / 0 Error / 0 Skipped），`ruff` 与 `pyright` 均为 0 Error。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`core/config.py`、`tests/test_config.py`）与已覆盖的 17 项配置裁剪/降级规则摘要；
2. 4 条离线验收命令的完整执行结果与统计；
3. 红线检查项自检结论（零 `astrbot` 依赖、脏值无异常、脱敏通过、Wave 1 退出门禁满足情况）；
4. 如发现 `_conf_schema.json` 与 `docs/02_data_and_config_contracts.md` 存在偏差，立即停止并上报主会话。
