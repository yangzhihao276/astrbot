# 子任务书 `T3.2`：纯离线端到端仿真集成测试（`tests/test_main_integration.py`）

## 1. 任务元信息

- **任务 ID**：`T3.2`
- **所属波次**：Wave 3（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：强串行门禁（完成后决定 Wave 3 退出门禁是否通过）
- **建议子代理角色**：`E2E Integration Test Engineer`
- **权威契约与规范引用**：
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（三大钩子时序、标记传递与边界容错规格）
  - [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)（身份块、全群背景块、内置块剥离与私聊边界规格）
  - [../../docs/05_wave_development_handbook.md](../../docs/05_wave_development_handbook.md)（Wave 3 离线 E2E 验收标准）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：编写纯离线的 `tests/test_main_integration.py`，构造轻量级伪造 AstrBot 事件/请求/结果/组件/装饰器测试桩，完整加载并驱动 `main.py` 执行多轮异步群聊与私聊仿真，验证全部 8 类端到端关键场景与边界容错。
- **不在范围内**：不依赖真实 AstrBot 安装包或在线 QQ 连接；不修改 `main.py` 或 `core/*` 业务代码（若测试暴露出业务 Bug，必须先汇报主会话并按 [../../AGENTS.md](../../AGENTS.md) 第 5 节登记 Issue 后再派发修复）。

---

## 3. 前置依赖

- **阻塞前置**：`T3.1`（[01_main_hook_wiring.md](./01_main_hook_wiring.md)）100% 通过验收，`main.py` 已就位。
- **最小上下文读取清单**：本任务书、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)、`main.py`、`_conf_schema.json`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/03_wave3_host_integration/02_offline_e2e_simulation.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `docs/04_prompt_and_interaction_spec.md`
  - `docs/05_wave_development_handbook.md`
  - `main.py`、`core/*.py`、`_conf_schema.json`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `tests/test_main_integration.py`
- **禁止触碰边界**：
  - 严禁在本任务中直接修改 `main.py`、`core/*`、其他 `tests/test_*.py`、`docs/*`、`tasks/*`、`README.md`。
  - 严禁污染全局 `sys.modules` 导致其他测试文件状态泄露（使用 `monkeypatch` 或清理机制严格隔离伪造的 `astrbot` 模块桩）。

---

## 5. 核心交付物与实现要点

1. **`tests/test_main_integration.py`**（纯离线轻量 E2E 仿真套件）：
   - **轻量伪造 AstrBot 宿主桩**：
     - 在测试夹具内通过 `monkeypatch.setitem(sys.modules, ...)` 注入极简伪造的 `astrbot.*` 模块（含 `Star`、`Context`、`EventMessageType`、`MessageType`、`filter` 透传装饰器并记录 `priority`、`TextPart`、`ProviderRequest`、`AstrMessageEvent`、`MessageEventResult` 与 9 类伪造消息组件）；
     - 伪造 `AstrMessageEvent` 支持 `get_platform_id()`、`get_group_id()`、`get_sender_id()`、`get_sender_name()`、`get_message_type()`、`unified_msg_origin`（模拟 `unique_session: true` 下 `<sender_id>_<group_id>` 隔离会话 UMO）、`get_messages()`、`get_result()`、`get_extra()` / `set_extra()` 以及 `stop_event()` 调用计数器（用于断言全程调用次数恒为 `0`）；
     - 使用标准库 `asyncio.run(...)` 驱动异步钩子执行，无需额外引入第三方异步测试插件。
   - **覆盖 8 大核心端到端场景**：
     1. **多群严格隔离**：群 A（`<GROUP_ID_A>`）与群 B（`<GROUP_ID_B>`）交错发言与回复，验证群 A 注入内容绝不包含群 B 任何消息，反之亦然；
     2. **多用户并发防复读与全群共享视野**：同群伴侣 A 发言 → 触发 LLM 并回复 A → 熟人 B 发言触发 LLM，验证 B 注入的全群背景包含 A 的发言和机器人对 A 的回复，且 B 身份块正确识别为熟人 → A 再次发言触发 LLM，验证 A 身份块识别为伴侣、群背景**包含 B 的发言及机器人对 B 的回复**，但**绝不重复包含 A 上一轮发言与机器人刚回给 A 的内容**；
     3. **`/reset` 与 `/new` 双保险恢复视野**：分别验证（a）已读到最新游标的成员在群内发送 `/reset` 或 `/new`（即使 `req.contexts` 因人设含 `begin_dialogs` 仍非空，依赖 Hook 1 主动 `reset_cursor` 仍能回补最近 `initial_inject_messages` 条群背景，且不影响同群其他成员游标）以及（b）后台清空导致 `req.contexts` 为空时由 `is_fresh_session = not bool(req.contexts)` 触发回补；
     4. **命令回执与非 LLM 回复不入缓冲**：模拟 `/reset`、`/sid` 或第三方命令插件响应（直接进入 `after_message_sent` 而未经过 `on_llm_request`，缺失 `_ga_llm_triggered` 标记），验证该回复绝不写入群缓冲，其他成员后续视野中不出现命令回执；
     5. **内置 `group_icl_enable` 上下文精准剥离**：在 `req.extra_user_content_parts` 中预置 `[时间戳提醒块, User ID 提醒块, 内置 "--- BEGIN CONTEXT--- ... You are in a group chat." 残缺块]`，验证 `strip_builtin_group_context=True` 时仅移除内置残缺块、完整保留时间戳与 User ID 提醒块，并正确追加插件身份块与全群共享背景块（同时核验 `on_llm_request` 注册优先级为 `-10`）；
     6. **私聊零跨群记忆与 `inject_identity_in_private` 开关**：先在群 A（`<GROUP_ID_A>`）产生多条群聊记录，再以私聊事件（`group_id=""` / 非 `GROUP_MESSAGE`）触发 `on_llm_request` 与 `after_message_sent`，验证私聊请求**绝不注入任何群背景块**、绝不修改群缓冲或游标，且完整验证 `inject_identity_in_private=True` 时正常注入无状态身份判定块、`inject_identity_in_private=False` 时不注入身份块；
     7. **配置热生效**：在同一插件实例生命周期内动态修改 mock `config` 字典（切换 `enabled=False/True`、`inject_identity_in_private=False/True`、增删群白/黑名单、调小 `buffer_max_size`、更新 `partner_ids` 与 `user_profiles_json`），验证无需重建实例即在下条事件中生效；
     8. **边界与异常容错**：模拟 `group_id=""`、纯空白/斜杠消息、损坏 `user_profiles_json`、构造抛出异常的畸形 `event`/`req` 对象，验证三个钩子均不向外抛出未捕获异常，且所有场景下 `event.stop_event()` 调用次数恒为 `0`。

---

## 6. 红线检查项

- **零线上与零宿主依赖**：全程纯本地离线执行，严禁连接网络或读取真实 AstrBot 目录。
- **测试隔离性**：伪造 `sys.modules` 桩必须通过 `monkeypatch` 自动恢复，确保全仓 `pytest` 运行顺序无关、无跨文件污染。
- **强制脱敏**：全仓含测试夹具严禁构造 32 位十六进制字符串；所有测试用户 ID 统一使用语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`），昵称、群号与台词全部采用脱敏占位字符串（如 `<PARTNER_NICKNAME>`、`<GROUP_ID_A>`、`<GROUP_ID_B>`）。
- **Bug 发现纪律**：如 E2E 测试暴露 `main.py` 或 `core/*` 真实缺陷，不得顺手修改业务代码；须记录最小复现信息并上报主会话按 [../../AGENTS.md](../../AGENTS.md) 第 5 节先开 Issue 再修复。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_main_integration.py -v
uv run pytest -v
uv run ruff check .
uv run ruff format --check .
uv run pyright
```

- **必须覆盖的核心测试场景清单**：完整对应第 5 节列出的全部 **8 大端到端场景**（多群隔离、多用户并发防复读、`/reset` 与 `/new` 恢复、命令回执过滤、内置块剥离不误删、私聊零跨群记忆、配置热生效、异常容错与零 `stop_event()` 调用）。
- **通过标准**：上述 5 条命令全部退出码为 `0`；全仓 `pytest -v` 100% 通过（0 Failed / 0 Error / 0 Skipped），`ruff` 与 `pyright` 均为 0 Error、0 Warning。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. `tests/test_main_integration.py` 的伪造桩设计与 8 大 E2E 场景用例清单；
2. 5 条离线验收命令的完整执行结果与全仓测试通过统计；
3. 红线检查项自检结论（纯离线、无 `sys.modules` 污染、零 `stop_event()`、脱敏通过、Wave 3 退出门禁满足情况）；
4. 若发现任何 `main.py` 或 `core/*` 行为缺陷，附上复现用例名称、实际/预期差异，供主会话建 Issue 并派发修复。
