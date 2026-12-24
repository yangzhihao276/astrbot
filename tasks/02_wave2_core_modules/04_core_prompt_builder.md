# 子任务书 `T2.4`：提示词拼装与内置上下文精准剥离（`core/prompt_builder.py`）

## 1. 任务元信息

- **任务 ID**：`T2.4`
- **所属波次**：Wave 2（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：可并行（与 `T2.1`、`T2.2`、`T2.3` 文件范围完全互斥；多写并行时须采用工作区隔离）
- **建议子代理角色**：`Prompt Builder Core Implementer`
- **权威契约与规范引用**：
  - [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)（`<system_reminder>` 身份判定块模板、只读全群背景块模板、防串台硬约束与内置 `group_icl_enable` 块剥离规则）
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（`PromptBuilder` / 纯函数签名与返回结构）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（`SenderIdentity`、`GroupRecord`、`PluginSettings` 模型）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（零 `astrbot` 导入红线）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：实现纯标准库的 `core/prompt_builder.py`，负责拼装 `<system_reminder>` 身份判定块与只读全群共享背景块（含防串台硬约束），并提供 AstrBot 内置 `group_icl_enable` 残缺上下文块的精准判定与剥离能力（绝不误删时间戳、User ID 等其他合法提醒块），同时编写 `tests/test_prompt_builder.py`。
- **不在范围内**：不直接导入 `astrbot.core.agent.message.TextPart`（由 `T3.1` 的 `main.py` 负责包装为宿主 `TextPart`）；不读取群缓冲或调用身份解析器。

---

## 3. 前置依赖

- **阻塞前置**：Wave 1 退出门禁（`T1.1`、`T1.2`）100% 通过。
- **最小上下文读取清单**：本任务书、[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、`core/models.py`、`core/ports.py`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/02_wave2_core_modules/04_core_prompt_builder.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `docs/04_prompt_and_interaction_spec.md`
  - `core/models.py`、`core/ports.py`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `core/prompt_builder.py`
  - `tests/test_prompt_builder.py`
- **禁止触碰边界**：
  - 严禁修改 `core/models.py`、`core/ports.py`、`core/config.py`、其他 Wave 2 模块（`identity.py` / `buffer.py` / `formatter.py`）、`main.py`、`tests/test_architecture_boundaries.py`、`docs/*`、`tasks/*`。

---

## 5. 核心交付物与实现要点

1. **`core/prompt_builder.py`**（纯标准库提示词拼装与剥离索引定位器）：
   - **冻结公开符号与接口签名**（严格对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）：
     - 导出类 `PromptBuilder`，实现以下 4 个公开方法并返回 `core.models.PromptBlocks`（`TextPartLike` 仅可按需用于静态类型注解，运行态严禁 `isinstance` 检查）：
       - `build_identity_block(identity: SenderIdentity, settings: PluginSettings) -> str | None`
       - `build_group_context_block(records: Sequence[GroupRecord], settings: PluginSettings) -> str | None`
       - `find_builtin_group_context_indices(existing_parts: Sequence[object]) -> tuple[int, ...]`
       - `build(*, identity: SenderIdentity | None = None, records: Sequence[GroupRecord] = (), settings: PluginSettings, is_group: bool, existing_parts: Sequence[object] = ()) -> PromptBlocks`
   - **身份判定 `<system_reminder>` 块生成（`build_identity_block` & `build`）**：
     - 触发规则对齐 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)：若 `identity is None` 则直接令 `identity_block = None`（支持上层短路免解析身份）；否则群聊需 `settings.inject_identity_reminder is True`，私聊（`is_group=False`）需同时满足 `settings.inject_identity_reminder and settings.inject_identity_in_private`；
     - 严格按契约模板输出三类身份分支：
       1. `role == "partner"`：清晰标注当前发言者、`user_id`、`partner_label` 与 `partner_hint`；
       2. `role == "known"`：清晰标注当前发言者、外号/备注（`alias` / `note` 组合不留空括号或多余逗号）以及 `member_hint`；
       3. `role == "member"`：清晰标注普通群友身份与 `member_hint`。
   - **只读全群背景 `<system_reminder>` 块生成（`build_group_context_block` & `build`）**：
     - 仅在 `is_group=True` 且 `len(records) > 0` 时生成；非群聊或 `records` 为空时返回 `None`（**零多余 Token 注入**）；
     - **v1.1 零重复格式化热路径**：直接使用模块级静态头尾常量（包含 `<system_reminder>`、说明、`--- BEGIN SHARED GROUP CONTEXT ---` / `--- END SHARED GROUP CONTEXT ---` 与防串台硬约束），主体直接 `"\n".join(r.rendered_line for r in records)` 消费 `GroupRecord.rendered_line` 预渲染结果，严禁在每次 LLM 请求时重复拼装单条记录行。
   - **内置 `group_icl_enable` 残缺上下文块精准索引定位（`find_builtin_group_context_indices`）**：
     - 运行态严格使用 **`text = getattr(part, "text", None)` 与 `isinstance(text, str)`**，**严禁在运行态热路径调用 `isinstance(part, TextPartLike)`**，且**绝不导入 `astrbot.core.agent.message.TextPart`**；
     - 精准匹配条件对齐 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)：当且仅当 `isinstance(text, str)` 且同时包含 `"--- BEGIN CONTEXT---"` 与 `"You are in a group chat."` 时，返回对应升序无重复索引元组 `PromptBlocks.strip_builtin_indices`；
     - **严禁误删**：绝不命中时间戳提醒块、User ID 提醒块、本插件自身 `--- BEGIN SHARED GROUP CONTEXT ---` 块、仅含单一特征的第三方块或非文本 part；当 `settings.strip_builtin_group_context is False` 或 `is_group is False` 时，`PromptBlocks.strip_builtin_indices` 恒为空元组 `()`。
2. **`tests/test_prompt_builder.py`**：
   - 验证三类身份块（含 `identity=None` 与私聊 `inject_identity_in_private` 开关组合）、直接消费 `GroupRecord.rendered_line` 的全群背景块、空增量不注入、防串台约束、`find_builtin_group_context_indices` 精准索引定位与防误删、`PromptBlocks.injection_texts` 顺序等全部行为。

---

## 6. 红线检查项

- **依赖方向红线**：`core/prompt_builder.py` 仅允许导入 Python 标准库、`core.models` 与 `core.ports`；**严禁导入 `astrbot.*`** 或其他 Wave 2 模块。
- **模板保真**：`<system_reminder>` 标签、界标字符串、防串台硬约束文案与内置块匹配特征必须与 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md) 完全一致。
- **无副作用纯函数**：剥离过滤操作应避免对输入对象做破坏性异变或丢失非目标元素（严格遵循契约返回值语义）。
- **强制脱敏**：严禁在模板、注释或测试用例中出现或构造 32 位十六进制 OpenID、真实个人昵称/人设名或真实群聊台词；测试夹具统一使用语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`）。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_prompt_builder.py tests/test_architecture_boundaries.py -v
uv run ruff check core/prompt_builder.py tests/test_prompt_builder.py
uv run ruff format --check core/prompt_builder.py tests/test_prompt_builder.py
uv run pyright core/prompt_builder.py tests/test_prompt_builder.py
```

- **必须覆盖的核心测试场景清单**：
  1. 伴侣身份判定块：包含 `<system_reminder>`、占位昵称、语义化测试 ID（如 `"test_partner_uid_1"`）、`partner_label` 与 `partner_hint`；
  2. 已备注熟人身份判定块：分别覆盖「仅有 `alias`」「仅有 `note`」「同时有 `alias` 与 `note`」三种拼接排版，无残留空括号/多余标点；
  3. 普通群友身份判定块、`identity=None` 跳过身份块、总开关关闭（`inject_identity_reminder=False` 返回 `None`）及私聊开关组合（`is_group=False` 时 `inject_identity_in_private=True/False`）；
  4. 只读全群背景块：直接消费 `GroupRecord.rendered_line` 与静态头尾常量，验证包含起止界标、群友发言行、机器人回复行（含 `->` 回复对象与空 `reply_to_tag` 兜底）与防串台硬约束文本；
  5. 空增量与非群聊不注入：`records=[]` 或 `is_group=False` 时 `group_context_block` 恒为 `None`，不产出任何无效 `<system_reminder>`；
  6. 内置 `group_icl_enable` 块精准剥离索引（`find_builtin_group_context_indices` & `build`）：构造含 `.text` 属性及无 `.text` 属性的普通鸭子类型混合列表 `[时间戳块, User ID 块, 内置 "--- BEGIN CONTEXT--- ... You are in a group chat." 块, 本插件自身块, 第三方插件块, 非文本图片 part]`，开启剥离后断言 `PromptBlocks.strip_builtin_indices == (2,)`，其余项均不被命中，且实现绝不依赖运行态 `isinstance(..., TextPartLike)`；
  7. 剥离开关关闭（`strip_builtin_group_context=False`）、非群聊（`is_group=False`）与伪类似块（仅含单一特征）时 `strip_builtin_indices == ()`；同时验证 `PromptBlocks.injection_texts` 严格先身份块后群背景块。
- **通过标准**：上述 4 条命令全部退出码 `0`；`pytest` 100% 通过（0 Failed / 0 Error / 0 Skipped），`ruff` 与 `pyright` 均为 0 Error。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`core/prompt_builder.py`、`tests/test_prompt_builder.py`）与提示词/剥离规则实现摘要；
2. 4 条离线验收命令的完整结果与用例统计；
3. 红线检查项自检结论（零 `astrbot` 依赖、防误删单测覆盖、防串台约束到位、脱敏通过）；
4. 如发现模板细节或剥离特征在设计文档中存在多处描述差异，停止自行修改并立即上报主会话。
