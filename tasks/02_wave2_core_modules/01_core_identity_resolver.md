# 子任务书 `T2.1`：发送者身份强识别解析器（`core/identity.py`）

## 1. 任务元信息

- **任务 ID**：`T2.1`
- **所属波次**：Wave 2（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：可并行（与 `T2.2`、`T2.3`、`T2.4` 文件范围完全互斥；多写并行时须采用工作区隔离）
- **建议子代理角色**：`Identity Core Implementer`
- **权威契约与规范引用**：
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（`IdentityLookupPort` 协议与 `IdentityResolver` 类接口）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（`SenderIdentity`、`UserProfile`、`PluginSettings` 模型定义）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（依赖边界红线）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：实现 `core/identity.py` 中的发送者身份解析器（满足 `core/ports.py` 的 `IdentityLookupPort` 协议），严格依据平台真实 `sender_id` 精确判定「亲密伴侣 > 已备注熟人 > 普通群友」优先级，彻底杜绝同名昵称冒充风险，并编写 `tests/test_identity.py`。
- **不在范围内**：不解析 AstrBot 原始事件对象；不拼装 `<system_reminder>` 提示词文本（归 `T2.4`）；不处理 `@` 组件链解析（归 `T2.3`）。

---

## 3. 前置依赖

- **阻塞前置**：Wave 1 退出门禁（`T1.1`、`T1.2`）100% 通过。
- **最小上下文读取清单**：本任务书、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、`core/models.py`、`core/ports.py`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/02_wave2_core_modules/01_core_identity_resolver.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `core/models.py`、`core/ports.py`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `core/identity.py`
  - `tests/test_identity.py`
- **禁止触碰边界**：
  - 严禁修改 `core/models.py`、`core/ports.py`、`core/config.py`、其他 Wave 2 模块（`buffer.py` / `formatter.py` / `prompt_builder.py`）、`main.py`、`tests/test_architecture_boundaries.py`、`docs/*`、`tasks/*`。

---

## 5. 核心交付物与实现要点

1. **`core/identity.py`**（实现 `IdentityLookupPort`）：
   - **唯一可信凭据**：仅基于平台真实 `sender_id`（例如 QQ 官方机器人的 32 位十六进制 OpenID）做严格精确匹配；对 `sender_id` 进行必要的首尾空白清理（精确大小写或归一化规则严格遵循 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）。
   - **严禁昵称授权**：绝对禁止用 `nickname` 反向匹配 `partner_ids` 或 `user_profiles`，防止群友改同名昵称冒充伴侣或熟人。
   - **确定性优先级与 O(1) 查表**：
     1. 使用 **`user_id in settings.partner_id_set`** 执行 O(1) 哈希查表判定伴侣身份（**严禁线性扫描 `settings.partner_ids` 元组**）→ `role = "partner"`（若同时存在于 `user_profiles`，按契约透传 `alias`/`note` 字段，但 `role` 必须保持 `"partner"`）；
     2. 命中 `settings.user_profiles`（O(1) 映射查表）→ `role = "known"`，读取并透传对应的 `alias` 与 `note`；
     3. 其余一切情况（包括 `user_id` 为空字符串或空白）→ `role = "member"`，绝不抛异常。
   - **支持配置热更新与 `@` 目标查询**：严格按 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 实现 `IdentityResolver`（实现 `IdentityLookupPort`），暴露 `resolve(user_id: str, nickname: str = "") -> SenderIdentity` 与 `lookup_display_tag(user_id: str, fallback_name: str = "") -> str`，支持每次传入最新 `PluginSettings` 实例化以配合热更新，并在无昵称时安全回退展示。
2. **`tests/test_identity.py`**：
   - 严格对齐 [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md) 第 6 节，使用语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`，严禁构造 32 位纯十六进制字符串）与占位昵称（如 `<PARTNER_NICKNAME>`、`<KNOWN_USER_1_NICKNAME>`）构建全分支测试。

---

## 6. 红线检查项

- **依赖方向红线**：`core/identity.py` 仅允许导入 Python 标准库、`core.models` 与 `core.ports`；严禁导入 `astrbot.*` 或其他 Wave 2 模块。
- **防冒充安全红线**：必须有显式单元测试验证「同昵称、不同 `sender_id`」时返回 `role == "member"`。
- **强制脱敏**：代码与测试夹具中严禁出现或构造 32 位十六进制 OpenID 及真实个人昵称/外号，测试夹具统一使用语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`）。
- **零副作用与无异常**：无文件/网络 IO，不修改传入的 `PluginSettings`，空值/异常输入均优雅降级返回 `member`。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_identity.py tests/test_architecture_boundaries.py -v
uv run ruff check core/identity.py tests/test_identity.py
uv run ruff format --check core/identity.py tests/test_identity.py
uv run pyright core/identity.py tests/test_identity.py
```

- **必须覆盖的核心测试场景清单**：
  1. 伴侣 O(1) 精确命中：语义化伴侣测试 ID（如 `"test_partner_uid_1"`）通过 `settings.partner_id_set` O(1) 命中，返回 `role == "partner"` 与正确 `display_tag`；
  2. 同名昵称防冒充：普通群友使用与伴侣完全相同的昵称（如 `<PARTNER_NICKNAME>`）但 `user_id` 不同（如 `"test_member_uid_1"`），断言返回 `role == "member"` 且绝不误判为 `partner`；
  3. 已备注熟人识别：命中 `user_profiles` 时返回 `role == "known"` 及准确 `alias`/`note`（含仅有 `alias`、仅有 `note`、两者皆有）；
  4. 优先级仲裁：同一 `user_id` 同时配置在 `partner_ids` 与 `user_profiles` 中时，严格判定为 `role == "partner"` 且 `display_tag` 恒为 `f"{base}(伴侣)"`；
  5. `lookup_display_tag` 与极端边界：验证 `@` 提及查询（伴侣/熟人/普通成员/空 `fallback_name` 回退）、未命中任何名单、空 `user_id`、空 `nickname`、首尾带空格的 `user_id` 均不抛异常且符合契约；
  6. 协议符合性：验证 `IdentityResolver` 实例完整实现 `core/ports.py` 中的 `IdentityLookupPort`（`resolve` 与 `lookup_display_tag`）。
- **通过标准**：上述 4 条命令全部退出码 `0`；`pytest` 100% 通过（0 Failed / 0 Error / 0 Skipped），`ruff` 与 `pyright` 均为 0 Error。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`core/identity.py`、`tests/test_identity.py`）与核心判定逻辑摘要；
2. 4 条离线验收命令的完整结果与用例统计；
3. 红线检查项自检结论（防冒充单测覆盖、零 `astrbot` 依赖、脱敏通过、未触碰其他并行任务文件）；
4. 如遇到与 `core/ports.py` 签名冲突，停止擅自改 `ports.py` 并立即上报主会话。
