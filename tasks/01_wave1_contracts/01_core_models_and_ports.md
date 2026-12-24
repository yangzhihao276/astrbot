# 子任务书 `T1.1`：冻结核心不可变数据模型与端口协议

## 1. 任务元信息

- **任务 ID**：`T1.1`
- **所属波次**：Wave 1（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（阻塞 `T1.2` 与整个 Wave 2）
- **建议子代理角色**：`Domain Contract Implementer`
- **权威契约与规范引用**：
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（v1.1 数据模型字段、`slots=True` 不可变性、派生索引/预渲染、`display_tag` 规则与默认值）
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（`GroupBufferPort`、`IdentityLookupPort`、`TextPartLike` 协议签名与返回类型）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（分层边界与依赖方向）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：实现纯标准库的 `core/models.py`（冻结 v1.1 高性能不可变领域数据模型、`slots=True` 内存优化、派生 O(1) 索引与预渲染行及 `SenderIdentity.display_tag` 渲染规则）与 `core/ports.py`（定义 `GroupBufferPort`、`IdentityLookupPort` 与纯静态类型协议 `TextPartLike`），并编写 `tests/test_models.py` 完成全分支离线单测。
- **不在范围内**：不实现配置解析逻辑（归 `T1.2`）；不实现身份判定器、环形缓冲、消息格式化或提示词拼装逻辑（归 Wave 2）；不引入任何 `astrbot` 类型。

---

## 3. 前置依赖

- **阻塞前置**：Wave 0 退出门禁（`T0.1`、`T0.2`）100% 通过。
- **最小上下文读取清单**：本任务书、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、[../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/01_wave1_contracts/01_core_models_and_ports.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `pyproject.toml`、`core/__init__.py`、`tests/test_architecture_boundaries.py`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `core/models.py`
  - `core/ports.py`
  - `tests/test_models.py`
- **禁止触碰边界**：
  - 严禁创建或修改 `core/config.py`、Wave 2 模块、`main.py`、`_conf_schema.json`、`metadata.yaml`、`docs/*`、`tasks/*`、`templates/*`。
  - 严禁修改 `tests/test_architecture_boundaries.py` 来绕过边界检查。

---

## 5. 核心交付物与实现要点

1. **`core/models.py`**（v1.1 高性能不可变数据模型与契约常量）：
   - 仅使用 Python 3.11+ 标准库（`dataclasses`、`types`、`typing`），**零内部依赖、零第三方依赖**。
   - 按 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 显式导出全部冻结符号：
     - `CONTRACT_VERSION: Final[str] = "1.1"`；
     - `RoleType`（`Literal["partner", "known", "member", "bot"]`）；
     - 6 个核心不可变 DTO 强制使用 `@dataclass(frozen=True, slots=True)`：`UserProfile`、`SenderIdentity`（含 `display_tag` 属性）、`GroupRecord`、`PluginSettings`、`NormalizedMessage`（含 `should_record` 属性）、`PromptBlocks`（含 `injection_texts` 属性）；
     - `make_group_key(platform_id: str, group_id: str) -> str`（空 `group_id` 抛 `ValueError`，空 `platform_id` 兜底 `"default"`）。
   - **`GroupRecord` 派生预渲染字段 `rendered_line`**：
     - 声明为 `rendered_line: str = field(init=False, repr=False, compare=False)`，在 `__post_init__` 中通过 `object.__setattr__` 一次预计算完成（成员发言：`f"[{self.timestamp}] {self.sender_tag}: {self.content}"`；机器人回复：`f"[{self.timestamp}] {self.sender_tag}(你) -> {self.reply_to_tag}: {self.content}"` 或 `reply_to_tag` 为空时兜底 `f"[{self.timestamp}] {self.sender_tag}(你): {self.content}"`），使 `PromptBuilder` 热路径零重复格式化；
   - **`PluginSettings` 派生 O(1) 查表索引**：
     - 声明 `partner_id_set: frozenset[str]`、`group_whitelist_set: frozenset[str]`、`group_blacklist_set: frozenset[str]`，三者均使用 `field(init=False, repr=False, compare=False)` 并在 `__post_init__` 中以 `object.__setattr__` 从对应 `tuple[str, ...]` 填充；
     - 集合原始字段保持不可变 `tuple[str, ...]` 与 `MappingProxyType[str, UserProfile]`，默认值与 `_conf_schema.json` 17 项脱敏默认值完全对齐（如 `bot_display_name = "助手"`、`partner_ids = ()`、`user_profiles = MappingProxyType({})`）。
   - 实现 `SenderIdentity.display_tag` 属性，严格对齐契约规则：
     - `base = self.nickname.strip() or (self.user_id[:8] if self.user_id else "unknown")`；
     - 伴侣（`role == "partner"`）→ `f"{base}(伴侣)"`；
     - 已备注熟人（`role == "known"` 且 `alias` 非空）→ `f"{base}({self.alias})"`；
     - 其余（包括 `role == "known"` 仅配 `note`、`role == "member"`、`role == "bot"`）→ `base`。
2. **`core/ports.py`**（跨边界抽象协议）：
   - 仅允许依赖 Python 标准库与 `core.models`。
   - 按 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 显式导出全部冻结 `Protocol`：
     - `GroupBufferPort`：抽象 `append_user_message`、`append_bot_reply`、`fetch_delta`、`reset_cursor`、`resize` 契约，为未来持久化扩展预留稳定边界；
     - `IdentityLookupPort`：抽象 `resolve(user_id, nickname="")` 与 `lookup_display_tag(user_id, fallback_name="")` 契约，使 `core/formatter.py` 解耦于 `core/identity.py` 具体实现；
     - `TextPartLike`：**仅用于静态类型检查（`pyright`）**，抽象只读 `.text -> str` 属性协议；**严禁标注 `@runtime_checkable`**，且运行态热路径严禁调用 `isinstance(part, TextPartLike)`。
3. **`tests/test_models.py`**（纯离线单元测试）：
   - 全面覆盖 `CONTRACT_VERSION == "1.1"`、6 个核心 DTO 的 `__slots__`（无 `__dict__`）与不可变性约束、`GroupRecord.rendered_line`、`PluginSettings` 的 O(1) `frozenset` 派生索引、`display_tag` 全分支、`make_group_key`、`NormalizedMessage.should_record`、`PromptBlocks.injection_texts`、契约默认值脱敏核验及 `GroupBufferPort` / `IdentityLookupPort` / `TextPartLike` 静态类型与非 `@runtime_checkable` 约束验证。

---

## 6. 红线检查项

- **依赖方向红线**：`core/models.py` 禁止导入任何 `core.*`、`astrbot.*` 或第三方模块；`core/ports.py` 仅允许导入标准库与 `core.models`。
- **契约冻结纪律**：模型类名、字段名、类型标注与 `Protocol` 方法签名必须与 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 及 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 100% 匹配，禁止擅自改名或省略字段。
- **强制脱敏**：模型默认值与测试夹具严禁出现或构造 32 位十六进制 OpenID 或真实个人昵称；测试夹具统一使用语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`）与占位昵称（如 `<PARTNER_NICKNAME>`）。
- **零副作用**：导入 `core/models.py` 与 `core/ports.py` 不得产生任何 IO、全局可变状态或环境变量读取。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_models.py tests/test_architecture_boundaries.py -v
uv run ruff check core/models.py core/ports.py tests/test_models.py
uv run ruff format --check core/models.py core/ports.py tests/test_models.py
uv run pyright core/models.py core/ports.py tests/test_models.py
```

- **必须覆盖的核心测试场景清单**：
  1. 契约版本、不可变性与 `__slots__` 验证：`CONTRACT_VERSION == "1.1"`；6 个核心 DTO 实例均无 `__dict__`（验证 `slots=True` 生效），且尝试就地修改任意字段抛出 `FrozenInstanceError`，`PluginSettings.user_profiles` 为只读映射；
  2. `GroupRecord.rendered_line` 预渲染验证：分别覆盖群成员发言、带 `reply_to_tag` 的机器人回复、空 `reply_to_tag` 兜底的机器人回复，并验证 `rendered_line` 不参与 `repr`/`==` 比较；
  3. `PluginSettings` 派生 O(1) 索引与默认值脱敏验证：`partner_id_set` / `group_whitelist_set` / `group_blacklist_set` 均为 `frozenset[str]` 且内容与对应 `tuple` 一致、不参与 `repr`/`==`；默认 `partner_ids == ()`、`user_profiles` 为空、`bot_display_name == "助手"`、`inject_identity_in_private is True`；
  4. `SenderIdentity.display_tag` 全分支：伴侣身份、带 `alias` 的熟人、仅有 `note` 无 `alias` 的熟人、普通群友、空昵称/纯空白昵称回退 `user_id[:8]`、空 `user_id` 与空昵称回退 `"unknown"`；
  5. 辅助逻辑与派生属性：`make_group_key` 正常拼接/空 `platform_id` 兜底 `"default"`/空 `group_id` 抛 `ValueError`；`NormalizedMessage.should_record`（普通文本、纯媒体、命令、空白）；`PromptBlocks.injection_texts` 固定先身份块后群背景块顺序；
  6. `GroupBufferPort`、`IdentityLookupPort` 与 `TextPartLike` 协议验证：最小化假实现类满足协议静态类型检查，且断言 `TextPartLike` 未启用 `@runtime_checkable`（对 `isinstance(obj, TextPartLike)` 抛出 `TypeError`）；
  7. `tests/test_architecture_boundaries.py` 同步回归通过，确认 AST 依赖边界与脱敏零违规。
- **通过标准**：上述 4 条命令退出码全为 `0`，`pytest` 100% 通过（0 Failed / 0 Error / 0 Skipped），`ruff` 与 `pyright` 均为 0 Error。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`core/models.py`、`core/ports.py`、`tests/test_models.py`）与冻结的类/协议清单；
2. 4 条离线验收命令的完整结果摘要（用例数、通过数、静态检查退出码）；
3. 红线检查项自检结论（零 `astrbot` 导入、契约字段 100% 对齐、脱敏通过）；
4. 如发现设计文档之间存在字段或签名不一致，暂停猜测并明确列出差异供主会话裁决。
