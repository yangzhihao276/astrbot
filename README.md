# astrbot_plugin_group_awareness

> **AstrBot v4.30.5 群聊共享视野、身份强识别与免唤醒续聊插件**
>
> **当前版本：`v0.2.0` 本地离线实现就绪（契约版本 `v1.2`，向后兼容 `v1.1` / `v1.0`，待人工确认后灰度部署）** — 插件已完成 Wave 0 ~ Wave 5 全部运行时代码实现与本地离线单元测试 / E2E 仿真 / 性能与内存基准核验（零运行态第三方依赖，适配 Python 3.11+ 与 AstrBot v4.30.5）。`v0.2.0` 新增两级漏斗免唤醒续聊与可选轻量小模型意图门禁，且**默认关闭（`followup_enable: false`）**，从 `v0.1.0` 升级零侵入、零行为变化，待人工确认后按脱敏交接单分阶段灰度上线。

---

## 1. 项目定位与设计目标

面向开启了「群聊隔离对话（`unique_session: true`）」的 **AstrBot v4.30.5** 群聊机器人运维者（优先适配 QQ 官方机器人 `qq_official` 等群聊平台），在不关闭会话隔离、确保群聊**绝不串人**且支持**多人并发回复**的前提下，通过独立、零侵入插件补齐以下三大核心能力：

1. **按真实群号共享的全群围观上下文**：绕开 `unique_session: true` 对 `session_id` / `UMO` 的改写，以 `platform_id:group_id` 为隔离键维护全群公开发言与机器人群回复的共享时间线。
2. **基于平台真实 `User ID` 的发送者身份强识别**：严格以 `event.get_sender_id()` 精确判定发送者身份与关系（杜绝按昵称匹配导致的改名冒充），并在 `@` 提及组件渲染中同步标注外号与身份，解决长上下文中模型漏匹配 32 位十六进制 OpenID 的问题。
3. **两级漏斗群聊免唤醒连续追问（`v0.2.0` 新增，默认关闭）**：
   - **功能 2（第一级：连续对话粘性窗口与零成本硬规则漏斗）**：机器人刚回复某成员后，在设定时间窗与轮次上限内，该成员直接补充追问（含纯图片追问）无需重复 `@` 机器人即可自然续聊，同时自动拦截 `@全体成员`、`@他人`、引用回复他人、排除前缀与纯标点/无文本非图媒体消息；
   - **功能 3（第二级：可选轻量小模型意图门禁）**：在第一级硬规则放行后，可选调用轻量快速模型提供商（支持 WebUI 下拉直选 `<FAST_INTENT_PROVIDER_ID>`）基于只读近期群聊切片做 `YES`/`NO` 语义二次把关，进一步避免在群友间闲聊时误插话。

---

## 2. 核心能力与明确不做项

### 2.1 核心能力

| 能力域 | 核心行为摘要 |
| --- | --- |
| **全群共享环形缓冲** | 按 `platform_id:group_id` 维护纯内存定长环形缓冲（`collections.deque`），非破坏性记录全群公开发言（自动过滤 `/` 指令与空消息）及机器人经由 LLM 触发并成功发出的群回复，分配群内单调递增序号 `seq`；`v0.2.0` 新增纯只读 `peek_recent` 切片供意图门禁零副作用读取。 |
| **隔离会话增量游标与 `/reset` 恢复** | 按每个成员的隔离 `UMO` 独立维护已读游标，仅注入自上次回复以来的群内新增发言及机器人对他人的回复（自动排除当前正触发消息防重复；回应后自动推进自身游标防自复读）；检测到新会话、`/reset` 或 `/new` 后同步清理游标与粘性窗口，并在下轮自动回补最近 `initial_inject_messages` 条群背景。 |
| **真实 `User ID` 身份强识别** | 严格按 `event.get_sender_id()` 精确匹配，将发送者划分为「亲密伴侣 / 已备注熟人（外号与备注）/ 普通群友」，并在渲染 `@` 组件时同步标注外号与身份。 |
| **消息链清洗与 `<system_reminder>` 注入** | 将 `Plain / At / AtAll / Reply / Image / Face / Record / Video / File` 等组件归一化为紧凑单行文本并按单条字数上限截断；在低优先级 `on_llm_request`（`priority=-10`）中通过 `ProviderRequest.extra_user_content_parts`（`TextPart`）注入「身份判定块」与「只读全群背景块（含防串台硬约束）」，并支持精准剥离 AstrBot 内置 `group_icl_enable` 残缺单人上下文以节约 Token。 |
| **功能 2：连续对话粘性窗口（`v0.2.0`）** | 默认关闭（`followup_enable: false`）。开启后按 `(group_key, sender_id)` 维护双层有界 LRU（`1024×512`）与单调时钟惰性过期（`600s`、零后台协程）；通过 11 步硬规则漏斗快速筛选候选追问（支持 `partner_only` / `all` 范围、时间窗、连续轮次上限、排除前缀、纯图片放行、防双回复与并发 `in_flight` 防重入），通过 Hook 1 异步生成器 `yield event.request_llm(...)` 复用该成员原有隔离会话无缝续聊。 |
| **功能 3：轻量小模型意图门禁（`v0.2.0`）** | 默认关闭（`followup_intent_gate_enable: false`）。仅在功能 2 硬规则放行后触发，以只读 `peek_recent`（复用 `rendered_line` 且按 `exclude_seq` 去重）构造约 200 Token 极简提示词，无状态调用轻量模型（`persist=False, request_max_retries=1`）；严格解析单一 `YES`/`NO`，不可解析输出一律保守拒绝，仅基础设施缺失/超时/异常按 `followup_intent_fallback_allow` 降级。 |
| **WebUI 27 项配置驱动与热生效** | 通过 [`_conf_schema.json`](_conf_schema.json) 暴露全部 27 项配置并支持 AstrBot WebUI 可视化热生效（含缓冲区容量热调与原生下拉直选 `followup_scope` / `followup_intent_provider_id`）；配置解析层提供强类型校验、合法范围级联裁剪与脏值安全兜底。 |

### 2.2 明确不做项（Non-Goals）

- **不做私聊 ↔ 群聊跨会话记忆互通**：仅解决群内共享围观视野、身份强识别与群内免唤醒追问，严禁打通私聊与群聊聊天记忆（`inject_identity_in_private` 仅提供无状态 ID 身份提醒，绝不读写任何群缓冲或粘性窗口状态）。
- **严禁跨群串流**：多群数据（环形缓冲、游标表与粘性窗口状态）均按 `platform_id:group_id` 严格隔离，任意群的数据绝不允许泄漏到其他群。
- **当前阶段不做磁盘/数据库持久化**：运行态采用纯内存环形缓冲、游标映射与粘性窗口追踪器，但通过 [`core/ports.py`](core/ports.py) 预留存储与追踪扩展接口。
- **严禁按昵称进行身份识别**：防止群成员通过修改群名片冒充伴侣或已备注熟人。
- **严禁侵入宿主系统**：不修改 AstrBot 核心源码，不自动改写宿主 `cmd_config.json`（如 `unique_session`、`group_icl_enable`、`streaming_response`）或人设 `begin_dialogs`。

---

## 3. 架构风格与 `v1.1` / `v1.2` 高性能热路径亮点

### 3.1 Clean Layered / Hexagonal-lite 分层架构

本项目以「领域核心彻底脱钩宿主框架」为首要红线：

```text
AstrBot v4.30.5 宿主运行时
  ├── @filter.event_message_type(GROUP_MESSAGE)  ──► AsyncIterator[ProviderRequest] (记录 + 可选续聊)
  ├── @filter.on_llm_request(priority=-10)       ──► ProviderRequest.extra_user_content_parts (TextPart)
  └── @filter.after_message_sent()               ──► 粘性窗口刷新（解耦）+ 机器人群回复回写
                │
                ▼  (唯一宿主适配边界，翻译为显式 DTO + 防重入/异常兜底)
           [ main.py ]  ── 唯一允许 import astrbot.* 的适配层
                │
                ▼  (单向依赖，严禁反向引用与循环依赖)
           [ core/ ]    ── 纯 Python 3.11+ 标准库领域核心（零 AstrBot 依赖）
                ├── core/models.py         契约 v1.2 10 个不可变 DTO、群隔离键与 O(1) 索引
                ├── core/ports.py          存储、身份查询、粘性追踪与 TextPart 协议端口
                ├── core/config.py         27 项配置强类型解析、脏值兜底与指纹缓存
                ├── core/identity.py       基于真实 User ID 的身份与外号解析器
                ├── core/buffer.py         纯内存环形缓冲、增量游标、双层 LRU 与只读 peek_recent
                ├── core/followup.py       粘性窗口追踪器、功能 2 硬规则漏斗与功能 3 意图门禁
                ├── core/formatter.py      消息链归一化、指令过滤与预算早停截断
                └── core/prompt_builder.py <system_reminder> 拼装与内置上下文精准剥离
```

- **唯一依赖方向**：`main.py` → `core/`；`core/` 内部严格遵循无环分层（例如 `core/followup.py` 仅依赖标准库 + `core/models.py` + `core/ports.py`），由 [`tests/test_architecture_boundaries.py`](tests/test_architecture_boundaries.py) 以 AST 静态守卫强制校验零 `astrbot` 导入。
- **并发与容错**：面向 `asyncio` 单线程事件循环保证内存缓冲、游标与粘性窗口读写原子一致；Hook 1 续聊路径内置 `(group_key, sender_id)` 级 `_followup_in_flight` 并发防重入并在 `finally` 中无条件释放；宿主三钩子均内置异常兜底，任何内部错误仅输出脱敏告警日志并安全降级，绝不阻断主消息流。

### 3.2 `v1.1` / `v1.2` 高性能热路径与有界内存亮点

1. **27 键配置快照指纹 O(1) 缓存 + `_CompiledRuntime` 复用**：[`core/config.py`](core/config.py) 通过 `compute_config_fingerprint` 与 `ConfigSnapshotCache` 在 27 项配置未变更时 O(1) 复用已解析配置（即使原地修改 `list` 如 `partner_ids` 或 `followup_exclude_prefixes` 也可即时检测失效并重解析）；[`main.py`](main.py) 基于同一指纹缓存 `_CompiledRuntime`，消除热路径重复 JSON 解析与对象重建开销。
2. **全部 10 个核心不可变 DTO 启用 `slots=True` + O(1) 索引 + `rendered_line` 预渲染**：[`core/models.py`](core/models.py) 中全部 10 个跨层 DTO（`UserProfile`、`SenderIdentity`、`GroupRecord`、`PluginSettings`、`NormalizedMessage`、`PromptBlocks`、`FollowupState`、`FollowupCandidateInput`、`FollowupDecision`、`IntentGateDecision`）均启用 `frozen=True, slots=True` 消除 `__dict__` 内存占用；`PluginSettings` 预建 `frozenset` 索引与小写前缀元组；`GroupRecord.rendered_line` 在入队构造期一次预渲染，供 [`core/prompt_builder.py`](core/prompt_builder.py) 与 [`core/followup.py`](core/followup.py) 零重拼共享消费。
3. **O(1)/O(k) 倒序早停环形缓冲 + `peek_recent` 只读早停 + 双层 LRU 防泄漏**：[`core/buffer.py`](core/buffer.py) 对无新增消息 O(1) 队尾早退、对少量新增走 `reversed(deque)` O(k) 倒序早停；`peek_recent(group_key, limit)` 同样走 O(limit) 倒序早停且严格零建桶、零游标读写与零 LRU 扰动；内置「单群 512 游标 + 全局 1024 群」双层有界 LRU 淘汰与 1 秒级时钟格式化缓存。
4. **`FollowupTracker` 双层有界 LRU + 单调时钟惰性过期 + 零后台协程**：[`core/followup.py`](core/followup.py) 采用与缓冲同构的 `1024×512` 双层有界 LRU 与单调时钟（`time.monotonic()`，免疫 NTP 校时），在读/写路径摊还 O(1) 清理超过 `600s` 的过期条目并回收空群桶，零后台协程与定时器泄漏。
5. **预算感知早停格式化器 + 关闭态与非 LLM 事件 O(1) 短路**：[`core/formatter.py`](core/formatter.py) 对 6 类静态媒体组件 O(1) 查表、对 `/` 指令 `startswith("/")` 快拒、在引用摘要（40 字）与整条消息两级实施预算感知早停（100KB 刷屏长文百倍加速并精确守卫 `has_media`）；[`main.py`](main.py) 在 `followup_enable=false` 时于 Hook 1 直接零开销 `return`（不 `yield`），且 Hook 3 首位检查 `_ga_llm_triggered is True` 实现非 LLM 事件零配置/缓冲访问短路。

---

## 4. 安装、平滑升级与灰度部署步骤（脱敏）

> 完整的可复制 `v0.2.0` 三阶段灰度交接清单、真机验收场景与一键回退指南见 [`templates/deployment_handover.example.md`](templates/deployment_handover.example.md)。本插件严禁在未经人工明确确认的情况下直接部署至线上环境。

### 4.1 运行前提与流式输出限制

- **宿主框架**：**AstrBot `v4.30.5`**（已开启群聊隔离对话 `unique_session: true`，重点适配 `qq_official` 等群聊适配器）；
- **运行环境**：**Python `3.11+`**（运行态仅使用标准库，**零第三方依赖**，无需在服务器额外执行 `pip install`）；
- **重要上游限制 — 流式输出模式（`streaming_response: true`）**：
  - 在 AstrBot `v4.30.5` 中，若宿主开启了流式输出（`streaming_response: true`），上游框架**不会触发 `@filter.after_message_sent()` 钩子（Hook 3）**；
  - 因此在流式模式下，**机器人群回复回写（`record_bot_replies`）与连续对话粘性窗口刷新（`followup_enable`）均不会生效**（Hook 1 群消息采集与 Hook 2 身份/群背景注入不受影响）；
  - 如需使用 `v0.2.0` 免唤醒续聊或记录机器人群回复，请确认 AstrBot 宿主处于默认非流式模式（`streaming_response: false`）。
- **异步生成器 `yield event.request_llm(...)` 续聊预期行为**：
  - 当两级漏斗全部通过时，Hook 1 异步生成器通过 `yield event.request_llm(prompt=..., session_id=event.session_id, image_urls=image_urls, conversation=conv)` 复用该成员当前已有的隔离会话触发主模型（自动经过 Hook 2 注入身份与全群增量背景，不会重复传入非空 `contexts`）；
  - 若目标成员尚未建立有效 `conversation`，插件将安全跳过而不自动新建会话；若群消息包含多张图片，单张 `convert_to_file_path()` 失败会容错跳过该图而不阻断文本续聊。

### 4.2 安装与平滑升级步骤

1. **同步纯净插件目录至目标宿主**：
   仅将运行必需文件放置到 `<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/`（严禁同步 `.git/`、`.venv/`、`__pycache__/`、`tests/`、`*.local.*` 等开发或本地敏感文件）：

   ```text
   <ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/
   ├── metadata.yaml
   ├── _conf_schema.json
   ├── main.py
   ├── README.md
   └── core/
       ├── __init__.py
       ├── models.py
       ├── ports.py
       ├── config.py
       ├── identity.py
       ├── buffer.py
       ├── followup.py
       ├── formatter.py
       └── prompt_builder.py
   ```

2. **WebUI 重载与加载检查**：
   - 登录 AstrBot WebUI 管理后台 → 进入「**插件管理**」页面 → 点击**重载插件**（若新目录或代码变更未被热发现，按标准运维流程安全重启 AstrBot 服务）；
   - 确认插件 `astrbot_plugin_group_awareness`（`v0.2.0`）状态为已启用，且后端日志无导入报错或 Schema 告警。

3. **平滑升级保证与推荐三阶段灰度顺序**：
   - **平滑升级零影响**：`v0.2.0` 新增的 `followup_enable` 与 `followup_intent_gate_enable` 默认均为 `false`，从 `v0.1.0` 直接覆盖升级后行为与 `v0.1.0` **100% 等价**，原有 17 项配置无缝沿用；
   - **推荐灰度顺序**：
     1. **阶段 1（零变更基线回归）**：保持 `followup_enable: false`，复核原有全群共享视野、真实 ID 身份强识别与 `/reset` 回补无任何回归；
     2. **阶段 2（仅伴侣粘性窗口灰度）**：开启 `followup_enable: true`、保持 `followup_scope: "partner_only"`（WebUI 下拉框默认）且 `followup_intent_gate_enable: false`，在单个测试群（通过 `group_whitelist` 圈定）验证伴侣窗口内免 `@` 追问、纯图片追问、`@他人`/引用他人/超窗/超轮次拦截与 `/reset` 清窗口；
     3. **阶段 3（按需开启轻量小模型意图门禁）**：在 WebUI 的 `followup_intent_provider_id` **原生下拉菜单**直接选择已配置的轻量快速模型（`<FAST_INTENT_PROVIDER_ID>`），将 `followup_intent_gate_enable` 设为 `true` 并保持 `followup_intent_fallback_allow: false`，实测群友间闲聊过滤与响应延迟；稳定后再按需评估是否将 `followup_scope` 下拉切换为 `all` 或扩大 `group_whitelist`。

4. **非侵入保证**：
   - 本插件**零修改** AstrBot 核心源码，绝不自动改写宿主 `cmd_config.json`（如 `unique_session`、`group_icl_enable`、`streaming_response`）或人设 `begin_dialogs`。

### 4.3 可选人工配合优化（非强制，插件不自动改动）

- **手动评估宿主内置 `group_icl_enable`**：插件默认开启 `strip_builtin_group_context: true`，会在每次群聊 LLM 请求时无侵入剥离宿主注入的残缺单人上下文块。待确认本插件长期稳定运行后，运维人员可**自行按需**在 AstrBot WebUI 手动关闭宿主内置 `group_icl_enable` 以节省宿主侧冗余内存记录开销。
- **手动微调人设 `begin_dialogs`**：若需要调整机器人面对陌生群友时的初始风格，可由运维人员自行在 WebUI 精简或调整人设 `begin_dialogs`；本插件绝不自动改动人设配置。

---

## 5. WebUI 27 项配置参数速查表

> 与 [`_conf_schema.json`](_conf_schema.json) 及权威契约 [`docs/02_data_and_config_contracts.md`](docs/02_data_and_config_contracts.md) **100% 一致**。所有配置均支持在 AstrBot WebUI 中修改后热生效（含缓冲区容量热调），配置解析层会对脏值、类型错误与越界值自动执行安全兜底与合法范围裁剪。

### 5.1 基础共享视野与身份识别配置（第 1 ~ 17 项，与 `v0.1.0` 100% 兼容）

| # | 配置键 | Schema 类型 | 契约默认值 | 合法范围 / 格式与调优说明 |
| --- | --- | --- | --- | --- |
| 1 | `enabled` | `bool` | `true` | 插件总开关；设为 `false` 可立即热停用全部群记录、续聊与提示词注入，实现秒级软熔断 |
| 2 | `buffer_max_size` | `int` | `80` | 合法范围 `[10, 500]`；单群共享环形缓冲容量（纯内存，热调即时生效）；高频活跃群可适度调大至 `100~150` |
| 3 | `max_inject_messages` | `int` | `25` | 合法范围 `[1, buffer_max_size]`；单次 LLM 请求最多注入的群增量消息条数；需控制 Token 时可收紧至 `15~20` |
| 4 | `initial_inject_messages` | `int` | `15` | 合法范围 `[1, max_inject_messages]`；新会话首问或执行 `/reset`、`/new` 后自动回补的近期群背景条数 |
| 5 | `max_chars_per_message` | `int` | `160` | 合法范围 `[20, 2000]`；单条归一化群消息最大字符数，超限自动预算早停截断并追加省略号 `…` |
| 6 | `record_bot_replies` | `bool` | `true` | 是否记录机器人自身经 LLM 触发并成功发出的群回复，让同群其他成员感知机器人的公开发言（与 `followup_enable` 粘性窗口刷新解耦） |
| 7 | `bot_display_name` | `string` | `"助手"` | 非空字符串；机器人在群聊流水与意图门禁中的展示名称，可按实际人设设为 `<BOT_DISPLAY_NAME>`（空串自动回退 `"助手"`） |
| 8 | `strip_builtin_group_context` | `bool` | `true` | 开启后仅在当次群聊请求中精准剥离 AstrBot 内置 `group_icl` 残缺单人上下文块，避免重复消耗 Token，不改宿主配置 |
| 9 | `inject_identity_reminder` | `bool` | `true` | 是否在 LLM 请求前注入高权重 `<system_reminder>` 真实 `User ID` 身份判定块，防长上下文漏认与改名冒充 |
| 10 | `inject_identity_in_private` | `bool` | `true` | 仅当同时开启 `inject_identity_reminder` 时生效；在私聊中仅注入无状态 ID 身份提醒，**绝不读写任何群缓冲或粘性窗口** |
| 11 | `partner_ids` | `list` | `[]` | 亲密伴侣平台真实 `User ID` 列表（例如 `["<PARTNER_OPENID>"]`）；严格精确匹配且优先于昵称与备注，默认空列表防硬编码 |
| 12 | `partner_label` | `string` | `"亲密伴侣"` | 非空字符串；伴侣身份在 `<system_reminder>` 身份结论中的角色关系标签（非用户昵称） |
| 13 | `partner_hint` | `text` | `"当前发言者是你的亲密伴侣（并非普通群友）。即使在公开群聊中也要立刻认出对方，语气自然熟稔、适当偏袒护短。"` | 非空文本；命中 `partner_ids` 时附带的行为引导语 |
| 14 | `member_hint` | `text` | `"当前发言者是普通群友，请保持公开群聊应有的分寸与距离，勿当作亲密伴侣对待。"` | 非空文本；未命中 `partner_ids` 时附带的行为引导语 |
| 15 | `user_profiles_json` | `text` | `"{}"` | JSON 对象字符串；键为平台真实 `User ID`，值为含 `alias` / `note` 的对象；格式非法时安全降级为空映射并输出脱敏告警日志 |
| 16 | `group_whitelist` | `list` | `[]` | 群聊白名单，支持裸群号 `<GROUP_ID>` 或带平台前缀 `<PLATFORM_ID>:<GROUP_ID>`；留空 `[]` 表示对全部非黑名单群生效（灰度阶段建议先填测试群 `<PLATFORM_ID>:<GROUP_ID_A>`） |
| 17 | `group_blacklist` | `list` | `[]` | 群聊黑名单，支持 `<GROUP_ID>` 或 `<PLATFORM_ID>:<GROUP_ID>`；**优先级高于白名单**，命中群始终跳过 |

### 5.2 两级漏斗免唤醒续聊与轻量意图门禁配置（第 18 ~ 27 项，`v0.2.0` 新增）

> **AstrBot WebUI 原生下拉直选体验**：
> - `followup_scope` 在 Schema 中声明了 `options: ["partner_only", "all"]`，WebUI 自动渲染为下拉选择框，直接点选即可；
> - `followup_intent_provider_id` 在 Schema 中声明了 `_special: "select_provider"`，WebUI 自动拉取你在 AstrBot 中已配置的大模型提供商列表并渲染为**原生下拉选择框**，直接选中轻量快速模型（例如 `<FAST_INTENT_PROVIDER_ID>`）即可，**完全无需手动查找或抄写 Provider ID**。

| # | 配置键 | Schema 类型 / 控件 | 契约默认值 | 合法范围 / 格式与调优说明 |
| --- | --- | --- | --- | --- |
| 18 | `followup_enable` | `bool` | `false` | **功能 2 总开关（默认关闭）**；关闭时 Hook 1 零开销直接返回，与 `v0.1.0` 行为 100% 等价；需先在非流式模式下开启 |
| 19 | `followup_scope` | `string`（WebUI **原生下拉选框** `options`） | `"partner_only"` | 可选值：`partner_only`（仅 `partner_ids` 亲密伴侣可免 `@` 续聊，灰度推荐）或 `all`（群内所有成员各自拥有独立粘性窗口）；非法值自动回退 `"partner_only"` |
| 20 | `followup_window_seconds` | `int` | `60` | 合法范围 `[5, 600]`（秒）；机器人回复某用户后，在此时间窗内收到其追问才进入续聊判定，超时自动关闭窗口 |
| 21 | `followup_max_turns` | `int` | `5` | 合法范围 `[1, 20]`；单次粘性窗口内最大连续免唤醒追问轮次，达上限后需再次 `@` 机器人或用唤醒词重置计数（防无限自激） |
| 22 | `followup_exclude_prefixes` | `list` | `[]` | 排除前缀列表（不区分大小写，自动去重去空白）；消息纯文本以任一前缀开头时直接拦截不触发续聊（如群内特定口令前缀） |
| 23 | `followup_intent_gate_enable` | `bool` | `false` | **功能 3 开关（默认关闭）**；仅当 `followup_enable=true` 时生效；开启后将硬规则放行的候选消息交由轻量小模型判定 `YES`/`NO` |
| 24 | `followup_intent_provider_id` | `string`（WebUI **原生下拉直选** `_special: "select_provider"`） | `""` | 在 WebUI 插件设置页直接通过下拉框选择已配置的轻量快速模型提供商（文档占位符 `<FAST_INTENT_PROVIDER_ID>`），无需手抄 ID；留空时按 `followup_intent_fallback_allow` 降级 |
| 25 | `followup_intent_context_messages` | `int` | `5` | 合法范围 `[1, 12]`；意图门禁通过 `peek_recent` 只读切片参考的近期群聊条数（自动排除当前消息本身，不影响任何成员增量游标） |
| 26 | `followup_intent_timeout_seconds` | `float` | `3.0` | 合法范围 `[0.5, 15.0]`（秒，拒绝 `bool`/`NaN`/`±inf`）；单次轻量小模型意图判定超时阈值，超时立即取消并按 `followup_intent_fallback_allow` 降级 |
| 27 | `followup_intent_fallback_allow` | `bool` | `false` | **默认 `false`（保守拦截防乱插话）**；仅在 Provider 缺失、超时或调用抛异常时生效；小模型正常返回但无法解析单一 `YES`/`NO`（`intent_unparseable`）时**始终保守拒绝，绝不触发本开关放行** |

**`user_profiles_json` 脱敏示例**（WebUI 文本输入框中直接填写合法 JSON 对象，键必须为平台真实 `User ID`）：

```json
{
  "<KNOWN_USER_1_OPENID>": {
    "alias": "<KNOWN_USER_1_ALIAS>",
    "note": "群内熟人"
  },
  "<KNOWN_USER_2_OPENID>": {
    "alias": "<KNOWN_USER_2_ALIAS>",
    "note": "群内协作机器人"
  }
}
```

---

## 6. 常见排错指引与零残留回退

### 6.1 常见排错指引（Troubleshooting）

| 现象 | 排查要点与处理方式 |
| --- | --- |
| **群内无共享背景注入** | 1. 核查 `enabled` 是否为 `true`；<br>2. 检查 `group_blacklist`（优先级最高）与 `group_whitelist` 是否排除了当前群（支持 `<GROUP_ID>` 与 `<PLATFORM_ID>:<GROUP_ID>`）；<br>3. 确认自上次回复当前成员以来，群内已有其他成员或机器人的**新增公开发言**（当前正触发请求的本条消息与 `/` 指令不会重复注入）；<br>4. 检查所用平台适配器是否正确返回非空 `event.get_group_id()`。 |
| **伴侣或熟人身份未识别** | 1. 确认 `inject_identity_reminder` 为 `true`；<br>2. 核对 `partner_ids` 与 `user_profiles_json` 中的键是否为**平台真实 `User ID` / OpenID**（严禁填写昵称，群名片变更不会影响真实 ID 匹配）；<br>3. 检查 `user_profiles_json` 是否为合法 JSON 对象（解析失败会自动安全降级为空映射 `{}` 并在后端输出脱敏告警日志）。 |
| **怀疑出现双份群背景块** | 1. 确认 `strip_builtin_group_context` 为 `true`；<br>2. 本插件 `on_llm_request` 优先级为 `-10`（晚于 AstrBot 内置默认优先级 `0`），仅当内置块同时包含 `"--- BEGIN CONTEXT---"` 与 `"You are in a group chat."` 联合标记时精准剥离；<br>3. 若使用了其他第三方群上下文插件，请核查其注入格式与优先级是否冲突。 |
| **开启后仍未触发免 `@` 续聊** | 请按以下清单逐项核查：<br>1. 确认 `enabled=true` 且 `followup_enable=true`，且当前群未被白/黑名单排除；<br>2. **核查宿主是否开启流式输出**：AstrBot `v4.30.5` 在 `streaming_response: true` 下不触发 `after_message_sent`，导致粘性窗口永不刷新；<br>3. 核查 `followup_scope`：默认 `"partner_only"` 仅放行 `partner_ids` 成员，普通/熟人群友需下拉切为 `"all"`；<br>4. 确认该用户近期已由机器人**成功完成过至少 1 次 LLM 回复**、尚未超过 `followup_window_seconds` 且未达到 `followup_max_turns` 上限，且该 `UMO` 存在有效历史 `conversation`；<br>5. 核查本条消息是否触发硬规则拦截：`/` 命令、`@全体成员`、`@他人`、引用回复已知他人、命中 `followup_exclude_prefixes`、或属于无图片的纯标点/空白/纯表情/纯语音/纯文件消息（**仅纯图片追问允许放行**）。 |
| **意图门禁始终不放行或超时降级** | 1. 确认已在 WebUI 的 `followup_intent_provider_id` 下拉框中正确选择了可用轻量模型（`<FAST_INTENT_PROVIDER_ID>`），留空或 Provider 不可用时在默认 `followup_intent_fallback_allow=false` 下会保守拦截并记录脱敏告警日志；<br>2. 若后端出现超时告警，请检查目标轻量模型首字延迟并适度调大 `followup_intent_timeout_seconds`（合法范围 `[0.5, 15.0]`），或换用更快的轻量模型；<br>3. 若轻量模型输出了长句/解释而非单一 `YES`/`NO`，插件会严格判定为 `intent_unparseable` 并强制拒绝（不走 `followup_intent_fallback_allow`），建议选用指令遵循稳定的快速模型。 |
| **连续快发多条消息仅回应第一条** | 属预期保护。Hook 1 按 `(group_key, sender_id)` 维度维护 `_followup_in_flight` 并发防重入集合并在 `await` 前后双次核查 `_has_send_oper` / `is_stopped()`，在上一条续聊请求完成前会跳过同一用户的并发重复触发，防止群内双回复。 |
| **`record_bot_replies=false` 时续聊窗口为何仍生效** | 属预期解耦设计。Hook 3 刷新 `FollowupTracker` 粘性窗口仅依赖 `followup_enable=true` 与非空 `result`，**独立于 `record_bot_replies`**；即使关闭机器人群回复入库，免唤醒续聊窗口仍正常工作。 |
| **`/reset` 或 `/new` 后的上下文与窗口行为** | 无需手动干预。Hook 1 优先检测到 `/reset` / `/new`（含 `@<BOT_DISPLAY_NAME> /reset`）时，会**同步清空**该成员的缓冲游标与连续对话粘性窗口：下一轮对话自动回补最近 `initial_inject_messages` 条群背景，且重置后不会因旧粘性窗口误触发免 `@` 续聊。 |
| **重启 AstrBot 后群背景与窗口变空** | 属预期设计。当前版本 `v0.2.0`（契约 `v1.2`）的环形缓冲、游标与粘性窗口均采用纯内存有界结构、零磁盘写入，重启后自动从空状态重新积累。 |
| **私聊未带入群聊记忆** | 属预期设计。当前版本明确不包含「私聊 ↔ 群聊」跨会话记忆互通以严守单群隐私边界；`inject_identity_in_private: true` 仅在私聊中提供无状态发送者 ID 身份提醒，绝不读写任何群缓冲或粘性窗口。 |

### 6.2 零残留分层回退与卸载步骤

1. **WebUI 分层秒级热回退（保留配置，无需卸载）**：
   - **仅回退功能 3（关闭小模型门禁）**：在 WebUI 将 `followup_intent_gate_enable` 设为 `false` 并保存，立即仅保留纯内存硬规则粘性窗口；
   - **回退至 `v0.1.0` 行为（关闭全部免唤醒续聊）**：在 WebUI 将 `followup_enable` 设为 `false` 并保存，立即恢复纯 `@` / 唤醒词触发模式；
   - **全插件秒级软熔断**：将 `enabled` 设为 `false` 并保存，或在「**插件管理**」页面点击**禁用** `astrbot_plugin_group_awareness`。
2. **目录级彻底卸载（零残留）**：
   在 WebUI 停用/卸载插件后，删除目标服务器上的 `<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/` 目录并重载插件，即可完全恢复至安装前状态（宿主 `cmd_config.json` 与人设 `begin_dialogs` 均未受任何改动）。
3. **完整上线交接与真机灰度验收清单**：详见 [`templates/deployment_handover.example.md`](templates/deployment_handover.example.md)。

---

## 7. 本地离线开发与全量质量门禁命令

- **运行态依赖**：Python `3.11+` 纯标准库，零第三方依赖。
- **开发态质量工具链**：`uv` + `ruff` + `pyright` + `pytest`（全量离线闭环，无需启动真实 AstrBot 进程或连接线上 QQ）。

```bash
# 1. 安装本地开发与测试依赖
uv sync --dev

# 2. 静态 Lint 检查
uv run ruff check .

# 3. 代码格式一致性校验
uv run ruff format --check .

# 4. 严格静态类型检查
uv run pyright

# 5. 全量本地离线单元测试、E2E 仿真联调与 AST 架构边界/脱敏守卫测试（覆盖全部 10 个测试文件）
uv run pytest -v

# 6. Wave 5 免唤醒续聊与轻量意图门禁专项核验
uv run pytest tests/test_followup.py -v

# 7. v1.1 / v1.2 性能与内存基准门禁（核验热路径加速比、10 DTO __slots__、双层 LRU 与 peek_recent）
uv run pytest tests/test_performance.py -v -s
```

---

## 8. 仓库目录与文档导航

> 本仓库遵循**单一事实源（SSOT）**原则：`docs/` 为权威设计与契约事实源，`tasks/` 为按波次拆分的实施任务树，`templates/` 仅存放完全脱敏的配置与交接模板。任何设计调整必须先更新 `docs/`，再同步 `tasks/` 与代码实现。

### 8.1 根目录、插件清单与运行时代码

| 路径 | 职责与定位 |
| --- | --- |
| [`AGENTS.md`](AGENTS.md) | AI 协作分工规范（主会话规划/统筹/只读验收 vs 执行子代理检索/编码/验证、任务书格式与 Bug 修复流程） |
| [`.gitignore`](.gitignore) | 仓库安全忽略规则（覆盖 Python 产物、测试/检查缓存、IDE/OS 文件、运行态数据日志及本地真实配置/密钥） |
| [`metadata.yaml`](metadata.yaml) | AstrBot 插件元数据清单（插件名、`v0.2.0` 版本号与简要帮助说明） |
| [`_conf_schema.json`](_conf_schema.json) | AstrBot WebUI 可视化配置 Schema（27 项冻结配置键定义、原生下拉控件声明与脱敏提示） |
| [`pyproject.toml`](pyproject.toml) | 本地开发与质量工具链配置（`v0.2.0`、运行态零依赖、`uv`、`ruff`、`pyright`、`pytest`） |
| [`main.py`](main.py) | 唯一允许导入 `astrbot.*` 的宿主适配器（Hook 1 异步生成器、三钩子装配、`_CompiledRuntime` 缓存、防重入与异常兜底） |
| [`core/__init__.py`](core/__init__.py) | `core` 领域核心包声明入口（纯 Python 3.11+ 标准库，零 `astrbot` 依赖） |
| [`core/models.py`](core/models.py) | 契约 `v1.2` 10 个不可变 `slots=True` DTO、`make_group_key` 与 `PluginSettings` O(1) 索引 |
| [`core/ports.py`](core/ports.py) | `GroupBufferPort`（含 `peek_recent`）、`IdentityLookupPort`、`FollowupTrackerPort` 与 `TextPartLike` 静态协议端口 |
| [`core/config.py`](core/config.py) | 27 项配置强类型解析、脏值兜底、白黑名单匹配与 `ConfigSnapshotCache` 指纹缓存 |
| [`core/identity.py`](core/identity.py) | 基于平台真实 `User ID` 的发送者与 `@` 提及身份解析器 |
| [`core/buffer.py`](core/buffer.py) | 纯内存环形缓冲、按 `UMO` 增量游标、O(1)/O(k) 倒序早停、只读 `peek_recent` 与双层有界 LRU |
| [`core/followup.py`](core/followup.py) | `FollowupTracker`（`1024×512` 双层 LRU + 单调时钟惰性过期）、功能 2 硬规则漏斗与功能 3 意图门禁 Prompt/容错解析 |
| [`core/formatter.py`](core/formatter.py) | 鸭子类型消息链归一化、`/` 指令快拒、静态媒体查表与两级预算感知早停截断 |
| [`core/prompt_builder.py`](core/prompt_builder.py) | `<system_reminder>` 身份块/全群背景块零重拼拼装与内置 `group_icl` 精准剥离 |

### 8.2 本地离线测试套件（`tests/`，共 10 个测试文件）

| 路径 | 职责与覆盖范围 |
| --- | --- |
| [`tests/test_architecture_boundaries.py`](tests/test_architecture_boundaries.py) | AST 架构红线守卫（`core/` 含 `core/followup.py` 零 `astrbot` 导入、单向分层、禁止磁盘/网络 I/O 与 `stop_event()`）、27 键 Schema 校验及全仓脱敏扫描 |
| [`tests/test_models.py`](tests/test_models.py) | 契约 `v1.2` 10 个核心 DTO 不变量、`slots=True`、`rendered_line` 预渲染与 `make_group_key` 单元测试 |
| [`tests/test_config.py`](tests/test_config.py) | 27 项配置解析、脏值与特殊浮点兜底、级联裁剪、白黑名单优先级与配置快照指纹缓存（含原地列表修改）测试 |
| [`tests/test_identity.py`](tests/test_identity.py) | 伴侣/熟人/普通群友精确 ID 识别、防改名冒充与 `@` 提及标注单元测试 |
| [`tests/test_buffer.py`](tests/test_buffer.py) | 环形缓冲容量热调、按 `UMO` 游标推进、`/reset` 回补、多群隔离、双层 LRU 淘汰与只读 `peek_recent` 零副作用测试 |
| [`tests/test_followup.py`](tests/test_followup.py) | `FollowupTracker` 单调时钟/双层 LRU/惰性过期、功能 2 全 13 类 `reason` 短路、无意义文本判定与功能 3 提示词/容错解析矩阵测试 |
| [`tests/test_formatter.py`](tests/test_formatter.py) | 全组件归一化、指令/空白过滤、预算感知早停截断与 `has_media` 语义守卫测试 |
| [`tests/test_prompt_builder.py`](tests/test_prompt_builder.py) | `<system_reminder>` 三类身份模板、全群背景拼装与内置 `group_icl` 双特征精准剥离测试 |
| [`tests/test_main_integration.py`](tests/test_main_integration.py) | 基于轻量伪造 AstrBot 事件的 `main.py` 三钩子离线 E2E 联调（含异步生成器续聊、防双回复、并发防重入、意图门禁、图片转换容错与 `record_bot_replies` 解耦） |
| [`tests/test_performance.py`](tests/test_performance.py) | `v1.1` / `v1.2` 性能与内存基准门禁（27 键配置指纹缓存、`N=500` 缓冲早停与 `peek_recent`、100KB 巨消息早停、Hook 3 短路、10 个 DTO `__slots__` 守卫、双层 LRU 与 `FollowupTracker` 惰性过期/零后台协程验证） |

### 8.3 权威文档、波次任务树与脱敏模板

| 路径 | 职责与定位 |
| --- | --- |
| [`docs/README.md`](docs/README.md) | 权威架构与契约文档总索引及阅读顺序指引 |
| [`docs/01_architecture_and_boundaries.md`](docs/01_architecture_and_boundaries.md) | 架构选型、模块分层、允许依赖方向、边界红线与并发/容错设计 |
| [`docs/02_data_and_config_contracts.md`](docs/02_data_and_config_contracts.md) | 契约 `v1.2` 10 个核心 DTO、27 项插件配置 Schema 与边界兜底规则 |
| [`docs/03_interface_and_hook_contracts.md`](docs/03_interface_and_hook_contracts.md) | AstrBot v4.30.5 生命周期钩子契约（含 Hook 1 异步生成器与 Hook 3 窗口刷新）、跨层端口与事件扩展协议 |
| [`docs/04_prompt_and_interaction_spec.md`](docs/04_prompt_and_interaction_spec.md) | 消息链归一化格式、身份标注模板、`<system_reminder>` 注入结构、内置上下文剥离及意图门禁提示词/解析规范 |
| [`docs/05_wave_development_handbook.md`](docs/05_wave_development_handbook.md) | 波次（Wave 0 ~ Wave 5）研发手册、串行/并行依赖图、本地离线验收门禁与发布确认流程 |
| [`tasks/README.md`](tasks/README.md) | 模块化实施任务树总索引与波次执行规则 |
| [`tasks/00_wave0_foundation/README.md`](tasks/00_wave0_foundation/README.md) | Wave 0 任务书：插件清单与配置 Schema + 工具链与 AST 架构红线守卫 |
| [`tasks/01_wave1_contracts/README.md`](tasks/01_wave1_contracts/README.md) | Wave 1 任务书：核心数据契约、扩展端口与配置解析层 |
| [`tasks/02_wave2_core_modules/README.md`](tasks/02_wave2_core_modules/README.md) | Wave 2 任务书：四大纯领域核心模块并行实现 |
| [`tasks/03_wave3_host_integration/README.md`](tasks/03_wave3_host_integration/README.md) | Wave 3 任务书：唯一宿主适配器 `main.py` 三钩子装配 + 纯离线 E2E 仿真测试 |
| [`tasks/04_wave4_release_readiness/README.md`](tasks/04_wave4_release_readiness/README.md) | Wave 4 任务书：`v0.1.0` 发布就绪、文档核验与人工上线交接 |
| [`tasks/05_wave5_followup_and_intent_gate/README.md`](tasks/05_wave5_followup_and_intent_gate/README.md) | Wave 5 任务书：`v0.2.0` 连续对话粘性窗口、轻量小模型意图门禁、异步生成器集成与全量离线终审 |
| [`templates/README.md`](templates/README.md) | 脱敏模板索引、本地复制使用指南与占位符说明 |
| [`templates/plugin_config.example.json`](templates/plugin_config.example.json) | 覆盖全部 27 项配置键的脱敏插件配置示例（合法 JSON） |
| [`templates/deployment_handover.example.md`](templates/deployment_handover.example.md) | `v0.2.0` 脱敏部署、三阶段灰度与回退交接清单模板 |

---

## 9. 波次开发进度总览（Wave 0 ~ Wave 5）

详细依赖关系、并发策略与门禁命令见 [`docs/05_wave_development_handbook.md`](docs/05_wave_development_handbook.md) 与 [`tasks/README.md`](tasks/README.md)。

| 波次 | 目标 | 调度属性 | 状态 | 任务入口 |
| --- | --- | --- | --- | --- |
| **Wave 0** | 插件清单与配置 Schema + 工具链与 AST 架构红线守卫 | **强串行门禁** | 已通过 | [`tasks/00_wave0_foundation/README.md`](tasks/00_wave0_foundation/README.md) |
| **Wave 1** | 核心数据契约、扩展端口与配置解析层 | **强串行门禁** | 已通过 | [`tasks/01_wave1_contracts/README.md`](tasks/01_wave1_contracts/README.md) |
| **Wave 2** | 四大纯领域核心模块并行实现 | **可并行推进** | 已通过 | [`tasks/02_wave2_core_modules/README.md`](tasks/02_wave2_core_modules/README.md) |
| **Wave 3** | 唯一宿主适配器 `main.py` 三钩子装配 + 纯离线 E2E 仿真测试 | **强串行集成** | 已通过 | [`tasks/03_wave3_host_integration/README.md`](tasks/03_wave3_host_integration/README.md) |
| **Wave 4** | `v0.1.0` 发布就绪、性能基准与人工上线交接 | **发布门禁** | 已通过 | [`tasks/04_wave4_release_readiness/README.md`](tasks/04_wave4_release_readiness/README.md) |
| **Wave 5** | `v0.2.0`（契约 `v1.2`）27 键配置、连续对话粘性窗口、轻量小模型意图门禁、Hook 1 异步生成器集成与全量离线终审 | **最终发布门禁** | 已通过（待人工确认灰度部署） | [`tasks/05_wave5_followup_and_intent_gate/README.md`](tasks/05_wave5_followup_and_intent_gate/README.md) |

---

## 10. 安全、脱敏与非侵入红线

1. **非侵入与零残留回退**：严禁修改 AstrBot 核心源码或自动改写宿主 `cmd_config.json`、人设 `begin_dialogs`；支持 WebUI 分层热关闭（关闭意图门禁 / 关闭 `followup_enable` / 关闭 `enabled`）或删除插件目录零残留回退至宿主原始状态。
2. **严格脱敏红线**：严禁将任何真实 32 位十六进制 OpenID、真实群号、真实个人昵称/外号、真实模型提供商 ID、真实服务器地址/绝对路径或凭据写入代码、文档、测试或提交历史。仓库中统一使用 `<PARTNER_OPENID>`、`<KNOWN_USER_1_OPENID>`、`<GROUP_ID>`、`<GROUP_ID_A>`、`<GROUP_ID_B>`、`<PLATFORM_ID>`、`<PARTNER_NICKNAME>`、`<BOT_DISPLAY_NAME>`、`<FAST_INTENT_PROVIDER_ID>`、`<ASTRBOT_PLUGINS_DIR>`、`<SERVER_HOST>` 等占位符；真实配置必须存放在 [`.gitignore`](.gitignore) 已忽略的本地文件中。
3. **异常安全不阻断**：所有宿主事件与钩子入口均内置异常捕获与安全降级策略，插件内部异常不得中断群聊正常收发。
4. **AI 协作边界**：在本仓库执行任务时必须严格遵守 [`AGENTS.md`](AGENTS.md) 中的角色分工与委派边界规范。
