# 子任务书 `T5.4`：`main.py` Hook 1 异步生成器改造、意图门禁集成与离线 E2E 闭环

## 1. 任务元信息

- **任务 ID**：`T5.4`
- **所属波次**：Wave 5（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（依赖 `T5.2` 与 `T5.3` 集成通过，阻塞 `T5.5` 性能与发布终审）
- **建议子代理角色**：`Host Adapter & E2E Integration Implementer`
- **权威契约与规范引用**：
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（Hook 1 异步生成器签名、`_has_send_oper`/`is_stopped` 防双触发、`At`/`AtAll`/`Reply`/`Image` 安全提取、意图门禁 `provider.text_chat` + `asyncio.wait_for`、活跃 `conv` 查询、`yield event.request_llm(...)` 及 Hook 3 解耦 `mark_bot_replied` 契约）
  - [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)（功能 2 自然追问与功能 3 意图门禁交互流、降级行为与私聊零跨群边界）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（27 项配置热生效与追问/意图门禁 DTO）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（唯一 AstrBot 宿主适配器薄层边界与严禁 `stop_event()` 红线）
  - [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)（Wave 5 离线 E2E 门禁要求）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：完成唯一宿主适配器 `main.py` 的 `v0.2.0` 增量接线——装配 `FollowupTracker` 与 `(group_key, sender_id)` 级 `in_flight` 并发防重入集合，将 Hook 1 升级为异步生成器 `AsyncIterator[ProviderRequest]` 并无缝串联功能 2（自然追问粘性窗口）与可选功能 3（轻量 LLM 意图门禁），在 `/reset`/`/new` 中同步清理粘性状态，在 Hook 3 中保留首位 `_ga_llm_triggered` 零分配短路并与 `record_bot_replies` 解耦调用 `mark_bot_replied`；同时升级 `tests/test_main_integration.py`，通过离线模拟 AstrBot `ProcessStage` 驱动异步生成器完成全链路 E2E 闭环验证。
- **不在范围内**：不修改任何 `core/*` 模块、`_conf_schema.json`、`metadata.yaml`、`pyproject.toml`、`tests/test_performance.py`、`README.md` 或 `templates/*`；不依赖真实 AstrBot 进程或在线网络（若集成中发现 `core/*` 缺陷，须按 [../../AGENTS.md](../../AGENTS.md) 第 5 节先向主会话报备并登记 Issue）。

---

## 3. 前置依赖

- **阻塞前置**：`T5.2`（[02_config_and_buffer_extensions.md](./02_config_and_buffer_extensions.md)）与 `T5.3`（[03_core_followup_domain_module.md](./03_core_followup_domain_module.md)）全部 100% 通过验收并已集成到同一工作区。
- **最小上下文读取清单**：本任务书、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)、`main.py`、`core/models.py`、`core/ports.py`、`core/config.py`、`core/buffer.py`、`core/followup.py`、`tests/test_main_integration.py`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/05_wave5_followup_and_intent_gate/04_main_async_generator_and_e2e.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `docs/04_prompt_and_interaction_spec.md`
  - `docs/05_wave_development_handbook.md`
  - `main.py`、`core/*.py`、`tests/test_main_integration.py`、`tests/test_architecture_boundaries.py`、`_conf_schema.json`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `main.py`
  - `tests/test_main_integration.py`
- **禁止触碰边界**：
  - 严禁修改 `core/*`、`metadata.yaml`、`_conf_schema.json`、`pyproject.toml`、`README.md`、`docs/*`、`tasks/*`、`templates/*`、除 `tests/test_main_integration.py` 外的其他测试文件。
  - 严禁在 `main.py` 中调用 `event.stop_event()`。
  - 严禁触碰 AstrBot 核心源码、宿主 `cmd_config.json` 或人设 `begin_dialogs`。

---

## 5. 核心交付物与实现要点

1. **`main.py`（AstrBot v4.30.5 宿主适配器 `v0.2.0` 增量升级）**：
   - **实例装配与并发防重入保护**：
     - 在插件实例中装配单例 `FollowupTracker`（实现 `FollowupTrackerPort`）以及 `(group_key, sender_id)` 级别的异步并发防重入集合（如 `self._followup_in_flight: set[tuple[str, str]]`）；
     - 凡涉及异步 `await`（如意图门禁 `provider.text_chat`、图片转换、活跃对话查询）的追问路径必须以 `try ... finally` 保护 `in_flight` 集合的增删，杜绝同群同用户连续发消息并发重入与异常泄漏导致锁死。
   - **Hook 1（`@filter.event_message_type(EventMessageType.GROUP_MESSAGE)`）升级为异步生成器 `AsyncIterator[ProviderRequest]`**：
     - **完整保留既有主干逻辑**：`is_group_enabled`、`make_group_key`、`/reset` & `/new` 检测、跳过 `handlers_parsed_params`、格式化写入 `GroupRingBuffer` 并记录 `event.set_extra("_ga_record_seq", seq)`；
     - **`/reset` 与 `/new` 同步清理粘性状态**：命中 `/reset` 或 `/new` 时，在调用 `self._buffer.reset_cursor(group_key, umo)` 之外，**同步清理该用户在当前群内的 `FollowupTracker` 粘性状态**（精确方法名对齐 `FollowupTrackerPort`），确保重置会话后不会误触发旧追问窗口，且不影响同群其他成员；
     - **`followup_enable=False` 零开销早退**：完成原群缓冲入队后，若 `not settings.followup_enable` 立即 `return`（不执行任何追问组件提取、状态查表或 `yield`），保持与 `v0.1.0` 100% 行为等价；
     - **防双触发门卫**：在进入追问评估前严格检查 `event._has_send_oper`（若已标记发送操作）、`event.is_stopped` / `event.is_stopped()`、宿主唤醒标记（按 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 对齐）以及 `(group_key, sender_id) in in_flight`，彻底防止与宿主原生 `@机器人`/唤醒词/其他插件响应产生双触发；
     - **安全防御性提取宿主消息组件信号**（全 `getattr` / 兼容兜底，不因字段缺失抛错）：
       - `At` / `AtAll`：准确识别 `@机器人`（对比 `self_id`）、`@所有人`（`AtAll` 组件或 `At(qq="all")` 大小写不敏感变体）与 `@其他成员`；
       - `Reply`：安全提取被引用发送者，特别兼容部分适配器返回 `Reply(sender_id=0)` / `None` / `""` 的情况，避免将其误判为引用他人或引发类型错误（严格对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）；
       - `Image`：检测是否含图片以支持规则层纯图片放行，并在确认需要触发 `event.request_llm(...)` 时才按需安全调用 `await image.convert_to_file_path()`（附逐图异常捕获与无效路径过滤）；
     - **串联功能 2（规则层）与可选功能 3（轻量 LLM 意图门禁）**：
       - 调用 `core.followup.evaluate_followup_candidate(...)` 完成功能 2 规则评估；被拦截则直接 `return`；
       - 若规则层通过且配置开启功能 3 意图门禁：
         - 通过 `self._buffer.peek_recent(group_key, limit=...)` 只读获取近期群聊背景（**零游标副作用**）；
         - 通过宿主 Context 解析轻量意图模型 Provider（支持 `followup_intent_provider_id` 指定及未指定时的契约默认回退策略）；
         - 调用 `build_intent_gate_prompt(...)` 组装 Prompt，并通过 `asyncio.wait_for(provider.text_chat(...), timeout=...)` 受控超时调用快模型；
         - 经 `parse_intent_gate_answer(...)` 解析判定结果；**遇超时、Provider 缺失或调用异常均保守降级拒绝、记录告警并安全退出，绝不外抛异常或抢话**；
     - **查询活跃对话 `conv` 并产出 `ProviderRequest`**：
       - 安全查询当前 `umo` 的活跃对话对象 `conv`（兼容 `conversation_manager` 异步查询，严格对齐 AstrBot v4.30.5 签名与 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）；
       - 推进追问粘性轮次并设置标记 `event.set_extra("_ga_followup_triggered", True)`；
       - 执行 `yield event.request_llm(...)`（传入对话历史/上下文、提示文本与已安全转换的图片路径列表等，精确参数以契约文档为准），交由 AstrBot 标准管线继续经 Hook 2 与 Hook 3 完成回复；
     - **外层异常全隔离与严禁 `stop_event()`**：全钩子外层 `try ... except Exception:` 捕获告警，绝不中断正常消息流。
   - **Hook 2（`@filter.on_llm_request(priority=-10)`）**：
     - 保持既有私聊/群聊严格分流、`_ga_llm_triggered` 标记、双保险回补与内置 `group_icl_enable` 残缺块精准剥离不变，无缝承接 Hook 1 `yield event.request_llm(...)` 触发的追问请求。
   - **Hook 3（`@filter.after_message_sent()`）**：
     - **保留首位 `_ga_llm_triggered` 零分配短路**：最首位检查 `if event.get_extra("_ga_llm_triggered") is not True: return`，避免命令回执或非 LLM 响应误刷新粘性窗口或入群缓冲；
     - **与 `record_bot_replies` 解耦调用 `mark_bot_replied`**：确认群聊启用且通过 `is_group_enabled(...)` 后，只要 `settings.followup_enable` 为真，**无论 `settings.record_bot_replies` 为 `True` 还是 `False`**，均调用 `self._followup_tracker.mark_bot_replied(...)` 刷新该发送者的粘性追问窗口；机器人回复入群缓冲继续独立受 `settings.record_bot_replies` 控制。
2. **`tests/test_main_integration.py`（离线模拟 `ProcessStage` 驱动异步生成器全链路 E2E 闭环）**：
   - **升级轻量离线 AstrBot 桩**：
     - 实现模拟 AstrBot `ProcessStage` 的离线异步生成器消费驱动器：执行 Hook 1 时若返回 `AsyncIterator`，逐项迭代消费产出的 `ProviderRequest` 并自动串联调用 Hook 2 `on_llm_request(priority=-10)` 与 Hook 3 `after_message_sent()`；
     - 扩展事件桩（支持 `get_self_id()`、`_has_send_oper`、`is_stopped()`、`request_llm(...)`、组件桩 `At`/`AtAll`/`Reply`/`Image.convert_to_file_path()`）与 Context 桩（支持 `conversation_manager` 活跃对话查询与可配置 `provider.text_chat` 返回/慢超时/抛异常）；
     - 保持 `monkeypatch` 严格隔离 `sys.modules`，零跨测试文件状态污染。
   - **守住既有 8 大 E2E 场景 100% 回归通过，并新增 Wave 5 全链路 E2E 用例覆盖**：
     1. 默认 `followup_enable=False`：Hook 1 零开销早退，不产出任何 `ProviderRequest`；
     2. 功能 2 全链路闭环：@机器人首轮回复 → Hook 3 刷新粘性窗口 → 窗口内免 @ 追问 → Hook 1 设 `_ga_followup_triggered=True` 并 `yield event.request_llm(...)` → Hook 2 注入全群共享视野与身份块 → Hook 3 刷新窗口并入群缓冲；覆盖最大轮次耗尽与窗口超时停止触发；
     3. Hook 3 解耦验证：`record_bot_replies=False` + `followup_enable=True` 时机器人回复不入群缓冲，但 `mark_bot_replied` 仍被调用且后续免 @ 追问正常触发；
     4. 范围与组件边界：`followup_scope`（`partner_only` vs `all`）、`At(qq=self_id)`、`AtAll` / `At(qq="all")`、`At(qq=other)`、`Reply(sender_id=0)` 安全放行 vs `Reply(sender_id=other)` 拦截、纯图片追问调用 `Image.convert_to_file_path()` 放行（含坏图转换异常兜底）、纯标点与无文本纯语音/表情拦截、`_has_send_oper` / `is_stopped` 防双触发；
     5. 功能 3 意图门禁全链路：`provider.text_chat` 返回 `YES` 放行（并断言 `peek_recent` 零游标污染）、返回 `NO` 拦截、`asyncio.wait_for` 超时降级拒绝、Provider 缺失或抛异常降级拒绝、以及同一 `(group_key, sender_id)` 挂起期间的 `in_flight` 并发防重入拦截与完成后自动释放；
     6. `/reset` 与 `/new` 同步清除游标与该用户粘性状态（不影响同群他人），命令回执（无 `_ga_llm_triggered`）不刷新粘性状态，私聊绝不触碰 `FollowupTracker`，全程 `event.stop_event()` 调用次数恒为 `0`。

---

## 6. 红线检查项

- **严禁阻断事件流**：`main.py` 绝对禁止调用 `stop_event()`，全链路 E2E 断言其调用次数恒为 `0`。
- **薄层适配纪律**：所有规则判定、粘性状态 LRU/TTL 与意图 Prompt 构造/解析必须委派给 `core/followup.py`，严禁在 `main.py` 中重复硬编码领域逻辑。
- **零双触发与并发安全**：严禁与宿主已有发送/唤醒/停止状态冲突重复触发 LLM；`in_flight` 集合必须有 `try ... finally` 保障无死锁残留。
- **私聊与命令回执隔离**：私聊路径绝不触碰 `GroupRingBuffer` 与 `FollowupTracker`；缺失 `_ga_llm_triggered` 的命令回执绝不入缓冲、绝不刷新粘性窗口。
- **强制脱敏与离线闭环**：全链路测试纯本地离线运行，测试夹具严禁构造 32 位十六进制字符串、真实个人昵称/群号或硬编码宿主绝对路径，统一使用语义化测试 ID（如 `"test_partner_uid_1"`）与标准占位符（`<GROUP_ID_A>`、`<FAST_INTENT_PROVIDER_ID>`）。

---

## 7. 本地离线验收命令与通过标准

```bash
# 1. 运行升级后的离线 E2E 仿真测试
uv run pytest tests/test_main_integration.py -v

# 2. 运行除性能基准外的全量功能、集成与 AST 边界/脱敏守卫测试
uv run pytest tests/test_architecture_boundaries.py tests/test_models.py tests/test_config.py tests/test_identity.py tests/test_buffer.py tests/test_formatter.py tests/test_prompt_builder.py tests/test_followup.py tests/test_main_integration.py -v

# 3. 静态规范、格式与类型检查
uv run ruff check main.py core/ tests/test_main_integration.py
uv run ruff format --check main.py core/ tests/test_main_integration.py
uv run pyright main.py core/ tests/test_main_integration.py
```

- **必须覆盖的核心测试场景清单**：
  1. 原有 `v0.1.0` 全部 8 大 E2E 场景 100% 回归通过；
  2. `followup_enable=False` 零开销早退与 `followup_enable=True` 全链路异步生成器闭环（`ProcessStage` 驱动 → `yield event.request_llm(...)` → `_ga_followup_triggered=True` → Hook 2 → Hook 3）；
  3. `record_bot_replies=False` 时 Hook 3 仍独立调用 `mark_bot_replied` 解耦生效；
  4. `_has_send_oper` / `is_stopped` 防双触发、`At` / `AtAll` / `At(qq="all")` / `Reply(sender_id=0)` / `Image.convert_to_file_path()` 全组件矩阵；
  5. 功能 3 意图门禁 `YES` / `NO` / 超时 / 异常 / `peek_recent` 零游标副作用与 `(group_key, sender_id)` 级 `in_flight` 并发防重入闭环；
  6. `/reset` & `/new` 同步清粘性状态、命令回执与私聊隔离、全链路零 `stop_event()` 调用。
- **通过标准**：上述 5 条命令退出码全为 `0`；`pytest` 0 Failed / 0 Error / 0 Skipped，`ruff` 与 `pyright` 均为 0 Error、0 Warning。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. `main.py` 异步生成器改造、防重入/防双触发、组件安全提取、意图门禁调用与 Hook 3 解耦的实现摘要；
2. `tests/test_main_integration.py` 的 `ProcessStage` 离线模拟设计与新增 E2E 场景清单；
3. 5 条本地离线验收命令的完整执行结果与用例统计；
4. 红线检查项逐条自检结论（零 `stop_event()`、薄层委派、未触碰 `core/*` 与宿主配置、强制脱敏通过）；
5. 若集成中发现任何 `core/*` 缺陷，禁止擅自改 `core/*`，附上最小复现信息汇报主会话按 [../../AGENTS.md](../../AGENTS.md) 第 5 节建 Issue 后处理。
