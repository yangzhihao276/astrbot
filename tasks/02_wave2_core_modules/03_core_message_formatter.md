# 子任务书 `T2.3`：消息链清洗、组件归一化与截断器（`core/formatter.py`）

## 1. 任务元信息

- **任务 ID**：`T2.3`
- **所属波次**：Wave 2（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：可并行（与 `T2.1`、`T2.2`、`T2.4` 文件范围完全互斥；多写并行时须采用工作区隔离）
- **建议子代理角色**：`Message Formatter Implementer`
- **权威契约与规范引用**：
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（格式化函数签名、组件 DTO/结构化协议与 `IdentityLookupPort` 注入方式）
  - [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)（9 类消息组件渲染格式、`@` 身份标注、40 字引用摘要与单条截断规则）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（`SenderIdentity`、`PluginSettings` 与消息 DTO）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（零 `astrbot` 导入红线）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：实现纯标准库的 `core/formatter.py`，将群聊消息组件序列与机器人回复组件序列归一化为紧凑单行文本，覆盖 `Plain / At / AtAll / Reply / Image / Face / Record / Video / File` 九类组件、`@` 身份/自称标注、`/` 指令与纯空白过滤、40 字引用摘要和 `max_chars_per_message` 截断，并编写 `tests/test_formatter.py`。
- **不在范围内**：不直接导入 AstrBot 的组件类（`astrbot.api.message_components.*`）；不直接导入 `core/identity.py` 具体实现（必须通过 `core/ports.py` 的 `IdentityLookupPort` 协作）；不写群缓冲或提示词块。

---

## 3. 前置依赖

- **阻塞前置**：Wave 1 退出门禁（`T1.1`、`T1.2`）100% 通过。
- **最小上下文读取清单**：本任务书、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)、`core/models.py`、`core/ports.py`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/02_wave2_core_modules/03_core_message_formatter.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `docs/04_prompt_and_interaction_spec.md`
  - `core/models.py`、`core/ports.py`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `core/formatter.py`
  - `tests/test_formatter.py`
- **禁止触碰边界**：
  - 严禁修改 `core/models.py`、`core/ports.py`、`core/config.py`、其他 Wave 2 模块（`identity.py` / `buffer.py` / `prompt_builder.py`）、`main.py`、`tests/test_architecture_boundaries.py`、`docs/*`、`tasks/*`。

---

## 5. 核心交付物与实现要点

1. **`core/formatter.py`**（纯标准库消息归一化器）：
   - **冻结公开符号与依赖接口**（严格对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）：
     - 导出类 `MessageFormatter`，提供 `detect_reset_command(components: Sequence[object], raw_text_fallback: str = "") -> bool` 与 `format_components(components: Sequence[object], *, settings: PluginSettings, identity_lookup: IdentityLookupPort | None = None, bot_self_id: str = "", raw_text_fallback: str = "") -> NormalizedMessage`；
     - 消费 `core.ports.IdentityLookupPort`（通过 `lookup_display_tag` 解析 `@` 目标标签）并产出 `core.models.NormalizedMessage`。
   - **9 类消息组件归一化与热路径优化**（通过 `type(comp).__name__` 与 `getattr` 鸭子类型识别，具体规则严格对齐 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)）：
     - `Plain`：保留正文，采用单次 C 级 `" ".join(text.split())` 完成全部换行与连续空白折叠（禁止高频热路径反复运行慢速正则或多次扫描）；
     - `At`：若目标 ID 匹配机器人自身 ID（`bot_self_id`），渲染为 `@{settings.bot_display_name}`；否则通过注入的 `IdentityLookupPort.lookup_display_tag(target_id, fallback_name)` 渲染 `@<display_tag>`，普通成员优先展示 `name`（无 `name` 回退目标 ID 摘要）；
     - **6 类静态媒体/全体组件 O(1) 字典查表**：将 `AtAll`（`[@全体成员]`）、`Image`（`[图片]`）、`Face`（`[表情]`）、`Record`（`[语音]`）、`Video`（`[视频]`）、`File`（`[文件]`）收拢至模块级静态映射表执行 O(1) 查表并置 `has_media=True`；
     - `Reply`：提取被引用消息正文并以 `" ".join(quote.split())` 折叠换行，按契约截取前 **40 字** 摘要渲染为 `[引用: <摘要>]`（超 40 字附加省略号 `…`；无可提取文本时输出 `[引用]`）；
     - 未知或非标准组件：安全忽略跳过，绝不抛出 `AttributeError`/`TypeError`。
   - **过滤与重置检测快径**：
     - `detect_reset_command` 提取首个非空白 `Plain` 文本（兼容前置 `@bot` + `/reset` 场景与 `raw_text_fallback`），先执行 **`leading_text.startswith("/")` O(1) 快拒**（普通群消息免 `split()` 与 `.lower()`）；仅当以 `/` 开头时判断首词忽略大小写是否命中 `{"/reset", "/new"}`，并在 `format_components` 中同步标记 `NormalizedMessage(is_command=True, is_reset_command=True)`；
     - 其余 `/` 前缀指令标记 `is_command=True`（`should_record == False`），绝不写入群缓冲；
     - 纯空白且不含任何有效媒体/引用占位符的消息返回 `text=""`（`should_record == False`）；
     - 纯媒体消息（如仅发送一张 `[图片]` 或 `[表情]`）标记 `has_media=True`，**不得误过滤**（`should_record == True`）。
   - **预算感知早停截断（保持 100% 精确 `has_media`）**：
     - 归一化过程中跟踪累计字符预算，一旦已收集文本超出 `settings.max_chars_per_message`，立即停止拼接/渲染后续大文本片段并做 `text[:limit] + "…"` 截断（标记 `truncated=True`）；
     - **不漏判媒体标记**：若触发早停时 `has_media` 仍为 `False`，须对剩余组件执行极轻量的类型检查（查静态媒体表或 `At`/`Reply` 类名），一旦命中即置 `has_media=True` 并终止扫描，保证尾部媒体组件的 `has_media` 100% 精确。
   - **统一兼容用户群消息与机器人回复链**：`format_components` 同时支撑群消息组件链与 `event.get_result()` 回复组件链清洗（含 `components` 为空时回退 `raw_text_fallback`）。
2. **`tests/test_formatter.py`**：
   - 使用轻量假组件对象与假 `IdentityLookupPort` 桩，对 9 类组件、混合消息链、`@` 身份与自称、`startswith("/")` 快拒与 `/` 过滤、40 字引用摘要、100KB 超长文本/多组件早停截断且不漏判尾部媒体 `has_media=True` 及未知组件容错进行全面离线测试。

---

## 6. 红线检查项

- **依赖方向红线**：`core/formatter.py` 仅允许导入 Python 标准库、`core.models` 与 `core.ports`；**严禁导入 `astrbot.*` 与 `core.identity`**。
- **格式与交互契约一致**：所有占位符文案、引用截断长度（40 字）与省略号样式必须严格对齐 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)。
- **异常隔离**：面对 `None` 组件、缺失属性字段、空消息链或极端超长文本，绝不抛出未捕获异常。
- **强制脱敏**：测试夹具严禁出现或构造 32 位十六进制 OpenID、真实昵称或真实对话语料，统一采用占位标识（如 `<BOT_DISPLAY_NAME>`、`<PARTNER_NICKNAME>`）与语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`）。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_formatter.py tests/test_architecture_boundaries.py -v
uv run ruff check core/formatter.py tests/test_formatter.py
uv run ruff format --check core/formatter.py tests/test_formatter.py
uv run pyright core/formatter.py tests/test_formatter.py
```

- **必须覆盖的核心测试场景清单**：
  1. 9 类组件全覆盖：`Plain`、`At`、`AtAll`、`Reply`、`Image`、`Face`、`Record`、`Video`、`File` 单测与混合消息链拼接测试；
  2. `@` 身份标注与自称识别：`@` 伴侣 ID 渲染伴侣标签、`@` 熟人 ID 渲染外号标签、`@` 机器人自身 ID 渲染 `@{bot_display_name}`、`@` 普通群友使用昵称或回退标识；
  3. `Reply` 40 字摘要边界：短引用（≤40 字不加省略号）、恰好 40 字、超 40 字（截断并加省略号）、含多行换行的引用文本、空引用文本；
  4. 过滤规则与快径：`/reset`、`/new`、`/RESET`、`@bot /reset`、`/sid`、带前导空白的 `  /help` 被准确识别过滤；普通非 `/` 文本触发 `startswith("/")` 快拒；纯空白/纯换行消息被过滤；纯 `[图片]` / `[语音]` 消息保留；
  5. 换行压缩与超长预算早停截断：多段 `\n\n` 通过 `" ".join(text.split())` 压为单行；**构造超长 100KB 文本及多组件链（如 `[Plain(100KB 文本), Plain("后续文本"), Image()]`）**，验证早停截断输出精确为 `limit + "…"`、`truncated=True`，且**绝不漏判位于尾部的媒体组件（断言 `has_media is True`）**；
  6. 容错边界：空链 `[]`、未知自定义组件、缺失 `text`/`qq`/`name` 属性的畸形组件不抛异常。
- **通过标准**：上述 4 条命令全部退出码 `0`；`pytest` 100% 通过（0 Failed / 0 Error / 0 Skipped），`ruff` 与 `pyright` 均为 0 Error。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`core/formatter.py`、`tests/test_formatter.py`）与组件归一化规则摘要；
2. 4 条离线验收命令的完整结果与用例统计；
3. 红线检查项自检结论（未导入 `astrbot` 与 `core.identity`、40 字引用与截断符合规范、脱敏通过）；
4. 如发现组件输入形态或指令跳过边界存在契约歧义，及时上报主会话裁决。
