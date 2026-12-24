# 子任务书 `T3.1`：AstrBot v4.30.5 宿主钩子薄层适配（`main.py`）

## 1. 任务元信息

- **任务 ID**：`T3.1`
- **所属波次**：Wave 3（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（阻塞 `T3.2` 离线 E2E 仿真）
- **建议子代理角色**：`Host Adapter Implementer`
- **权威契约与规范引用**：
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（AstrBot v4.30.5 三大钩子注册、优先级、`_ga_record_seq` / `_ga_llm_triggered` 标记、`/reset` & `/new` 游标重置与异常隔离契约）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（唯一宿主适配器职责与非侵入红线）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（配置热解析与 `group_key` 规则）
  - [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)（私聊/群聊注入范围与 `TextPart` 装配规则）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：实现插件入口 `main.py`，作为全仓**唯一 AstrBot v4.30.5 宿主适配器**，将 `core/config.py`、`core/identity.py`、`core/buffer.py`、`core/formatter.py`、`core/prompt_builder.py` 串联至 `GROUP_MESSAGE`、`on_llm_request(priority=-10)` 与 `after_message_sent()` 三个官方钩子，确保配置热生效、私聊零跨群记忆、命令回执不入缓冲与全链路异常隔离。
- **不在范围内**：不在 `main.py` 内重复实现任何缓冲、身份、格式化或拼装算法；不编写 E2E 集成测试文件（归 `T3.2`）；不修改 `core/*` 模块或宿主任何核心配置/源码。

---

## 3. 前置依赖

- **阻塞前置**：Wave 2 退出门禁（`T2.1`、`T2.2`、`T2.3`、`T2.4`）100% 通过。
- **最小上下文读取清单**：本任务书、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)、`core/config.py`、`core/identity.py`、`core/buffer.py`、`core/formatter.py`、`core/prompt_builder.py`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/03_wave3_host_integration/01_main_hook_wiring.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `docs/04_prompt_and_interaction_spec.md`
  - `core/*.py`、`metadata.yaml`、`_conf_schema.json`、`pyproject.toml`、`tests/test_architecture_boundaries.py`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `main.py`
- **禁止触碰边界**：
  - 严禁修改 `core/*`、`tests/*`、`metadata.yaml`、`_conf_schema.json`、`pyproject.toml`、`docs/*`、`tasks/*`、`README.md`。
  - 严禁触碰 AstrBot 核心源码、宿主 `cmd_config.json` 或人设 `begin_dialogs`。

---

## 5. 核心交付物与实现要点

1. **`main.py`**（唯一 AstrBot v4.30.5 宿主适配器）：
   - **插件类初始化与单例缓存编译态**：
     - 按 AstrBot v4.30.5 插件规范定义插件类（继承 `Star`，接收 `context` 与 `config`），在实例内持有单例 `ConfigSnapshotCache`、`MessageFormatter`、`PromptBuilder`、`GroupRingBuffer` 以及缓存运行态对象 `_CompiledRuntime(settings, identity_resolver)`；
     - 通过统一辅助方法调用 `self._config_cache.get_or_parse(self.config)`：仅当 `changed=True`（或首次初始化）时重建 `_CompiledRuntime(settings, IdentityResolver(settings))` 并按需调用 `self._buffer.resize(settings.buffer_max_size)`；配置未变更时 O(1) 零分配直接复用，既保持 WebUI 修改**无需重启即时热生效**，又消除每条消息重复解析 `json.loads` 与重建对象的开销。
   - **钩子 1：`@filter.event_message_type(EventMessageType.GROUP_MESSAGE)`（最优短路顺序）**：
     - ① 获取 `_CompiledRuntime` 并调用 `is_group_enabled(settings, platform_id, group_id)`（空名单下 O(1) 短路，未启用或空 `group_id` 立即返回）；
     - ② **单次构造并复用 `group_key = make_group_key(platform_id, group_id)`**（全钩子仅拼接一次）；
     - ③ **第一重保险（主动清游标 — 优先于命令过滤执行）**：最先调用 `formatter.detect_reset_command(...)`（非 `/` 文本 O(1) 快拒）检测 `/reset` 或 `/new` 指令（不区分大小写，兼容 `@机器人 /reset`）；命中后立即调用 `buffer.reset_cursor(group_key, umo)` 并返回、不把该指令写入群缓冲；即便人设配置了非空 `begin_dialogs`（导致重置后 `req.contexts` 仍非空），由于该 `umo` 游标已被清除，下一轮仍会稳定触发首次回补；
     - ④ 跳过已命中 `event.get_extra("handlers_parsed_params")` 的命令消息，随后调用 `formatter.format_components(...)` 清洗截断，若 `not normalized.should_record`（普通 `/` 指令或空白）立即返回；
     - ⑤ **延迟解析发送者标签**：仅在确认 `normalized.should_record is True` 需要入缓冲之后，才调用 `runtime.identity_resolver.resolve(...)` 获取 `display_tag` 并调用 `buffer.append_user_message(...)` 写入，将 `seq` 存入 `event.set_extra("_ga_record_seq", seq)`；
     - **严禁调用 `event.stop_event()`**，保证消息完整流入后续插件与 LLM 管线。
   - **钩子 2：`@filter.on_llm_request(priority=-10)`（最优短路顺序）**：
     - 设低优先级 `priority=-10`，确保在 AstrBot 内置插件（默认优先级 `0`）之后执行；
     - 获取 `_CompiledRuntime`，若 `not settings.enabled` 立即返回；
     - **私聊与群聊严格分流**：
       - 判断 `group_id = (event.get_group_id() or "").strip()` 是否有效（以及事件是否为群消息）；
       - **私聊分支（双开关优先短路）**：**绝不访问、绝不读写任何 `GroupRingBuffer` 或群游标，绝不注入全群背景块**；首位检查 `if not (settings.inject_identity_reminder and settings.inject_identity_in_private): return` 立即早退（免构造 `SenderIdentity` 与 `PromptBlocks`）；仅当双开关均为真时解析身份并通过 `PromptBuilder.build(..., is_group=False)` 生成无状态身份块，原地追加 `TextPart` 到 `req.extra_user_content_parts`；
       - **群聊分支**：校验 `is_group_enabled(settings, platform_id, group_id)` → 打标记 `event.set_extra("_ga_llm_triggered", True)` → 单次构造 `group_key` → **第二重保险（空历史兜底检测）**：计算 `is_fresh_session = not bool(req.contexts)`（与 Hook 1 的 `/reset` / `/new` 主动 `reset_cursor` 构成双保险：人设含 `begin_dialogs` 时由 Hook 1 第一重保险兜底，WebUI 后台清空等场景由 `is_fresh_session = not bool(req.contexts)` 兜底） → 读取 `exclude_seq = event.get_extra("_ga_record_seq")` 并调用 `buffer.fetch_delta(...)` → 按需解析 `identity`（当 `settings.inject_identity_reminder` 为 `False` 时可直接传 `identity=None`）并调用 `PromptBuilder.build(..., is_group=True, existing_parts=req.extra_user_content_parts)` → **原地追加快径**：当 `blocks.strip_builtin_indices == ()` 时直接对 `req.extra_user_content_parts` 原地追加 `TextPart(text=...)`（免额外列表拷贝）；仅当 `blocks.strip_builtin_indices` 非空时先安全过滤移除内置 `group_icl_enable` 残缺块（防索引偏移，绝不误删时间戳/User ID 提醒块）再依次追加 `blocks.injection_texts`。
   - **钩子 3：`@filter.after_message_sent()`（最优短路顺序）**：
     - ① **首位 O(1) 快拒**：最先检查 `if event.get_extra("_ga_llm_triggered") is not True: return`，在读取配置、解析身份或格式化结果之前直接过滤所有非 LLM 回复（`/reset`、`/sid`、第三方命令插件回执与框架报错提示）；
     - ② 获取 `_CompiledRuntime`，校验 `settings.record_bot_replies` 为真、确认为群聊且通过 `is_group_enabled(...)`；
     - ③ 提取 `event.get_result()` 回复消息链，经 `MessageFormatter.format_components` 归一化为紧凑单行正文（若为空则跳过）；
     - ④ 解析被回复目标用户 `display_tag`，调用 `buffer.append_bot_reply(...)` 写入机器人回复并**仅推进该目标 `umo` 的游标**。
   - **全局异常隔离**：
     - 三个钩子外层均使用 `try ... except Exception:` 捕获意外异常并通过 AstrBot `logger`（或标准库 `logging`）记录告警，**绝不向外抛出异常阻断正常对话**。
   - **静态检查与离线导入友好**：
     - 对 `astrbot.*` 导入与类型标注保持清晰规范，确保本地无真实 AstrBot 安装包时 `ruff`、`pyright`（配合 `pyproject.toml` 配置）及 `tests/test_architecture_boundaries.py` 均可 100% 离线通过。

---

## 6. 红线检查项

- **严禁阻断事件流**：`main.py` 中绝对禁止出现 `stop_event()` 调用。
- **私聊零跨群记忆**：私聊路径严禁读取或修改 `GroupRingBuffer`，零群背景泄露。
- **非侵入与零副作用**：严禁修改宿主 `cmd_config.json`、人设 `begin_dialogs` 或 AstrBot 核心模块。
- **薄层适配纪律**：核心业务规则必须委派给 `core/*`，`main.py` 只负责宿主对象提取、钩子编排、标记传递与 `TextPart` 包装。
- **异常隔离**：任何单条事件字段缺失（如 `group_id=""`、`get_result() is None`、`req.extra_user_content_parts is None`）均须安全兜底不崩主流程。
- **强制脱敏**：严禁硬编码真实 OpenID、真实昵称/人设名、真实群号或服务器路径。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_architecture_boundaries.py -v
uv run ruff check main.py core/ tests/
uv run ruff format --check main.py core/ tests/
uv run pyright main.py core/ tests/
python3 -c "import ast; from pathlib import Path; ast.parse(Path('main.py').read_text(encoding='utf-8')); print('OK: main.py AST valid')"
```

- **必须覆盖的验收检查点**：
  1. `main.py` 完整注册了 `GROUP_MESSAGE`、`on_llm_request(priority=-10)` 与 `after_message_sent()` 三个钩子；
  2. 静态检查与 AST 守卫确认 `main.py` 无 `stop_event()` 调用、无宿主文件写入、无敏感信息硬编码；
  3. 明确实现 `/reset` 与 `/new` 游标重置、`_ga_record_seq` / `_ga_llm_triggered` 标记传递、私聊零群缓冲访问与外层异常捕获；
  4. 已有全部单元测试（Wave 0~2）持续 100% 回归通过。
- **通过标准**：上述命令退出码全为 `0`，`ruff`、`pyright`、`tests/test_architecture_boundaries.py` 均为 0 Error、0 Warning。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. `main.py` 的钩子注册清单、事件标记与配置热生效实现摘要；
2. 全部离线静态检查、AST 守卫与回归测试命令执行结果；
3. 红线检查项逐条自检结论（无 `stop_event()`、私聊不碰群缓冲、异常全隔离、未改动 `core/*` 与宿主配置、脱敏通过）；
4. 如发现 `core/*` 现有接口无法满足某个 AstrBot v4.30.5 钩子细节，**严禁私自改 `core/*`**，应如实上报主会话走契约修订或 Issue 流程。
