# 01 架构设计、分层边界与依赖红线

> **文档归属**：权威设计事实源（SSOT）  
> **插件版本**：`v0.2.0`  
> **契约版本**：`v1.2`（向后兼容 `v1.1` / `v1.0`）  
> **适用宿主**：AstrBot v4.30.5（Python 3.11+ / `uv` 运行环境）

本文定义 `astrbot_plugin_group_awareness` 的问题根因、架构风格选型、分层与依赖方向、可自动化审计的红线清单、并发安全与热路径性能/有界内存设计原则、故障隔离策略，以及非侵入约束与未来扩展点（含 `v0.2.0` 新增的两级漏斗免唤醒续聊架构契约）。

---

## 1. 背景与问题根因

在 AstrBot 面向 QQ 官方机器人（`qq_official`）等群聊平台开启**群聊隔离对话（`platform_settings.unique_session: true`）**后，虽然避免了多人并发对话时的上下文串台，但会引发三个核心痛点：

1. **内置群上下文按隔离 `UMO` 分桶导致“视野失明”**：
   - AstrBot 内置群聊上下文模块使用 `event.unified_msg_origin`（`UMO`）作为缓存键。
   - 开启 `unique_session: true` 后，事件总线会将 `event.session_id` 改写为 `<sender_id>_<group_id>` 形态，使内置群上下文退化为“单人自言自语缓冲区”，同一群内其他成员的公开发言与机器人对其他成员的回复彼此不可见。
2. **消费即出队（`popleft`）模型无法服务多人隔离会话**：
   - 破坏性消费队列仅适用于“全群共用单个会话”模型；在隔离会话下，成员 A 触发 LLM 消费队列后，成员 B 将永久丢失该段群聊背景。
3. **长哈希 `User ID` 在长上下文中识别脆弱且存在冒充风险**：
   - QQ 官方机器人下平台提供的 `User ID` 是 32 位十六进制 OpenID（例如 `<PARTNER_OPENID>`），且用户群昵称可随时修改。
   - 仅依赖人设正文里的自然语言说明，模型在长上下文下极易漏匹配 OpenID；若改用昵称匹配，则容易被他人改同名昵称冒充高权限身份。

4. **群聊多轮连续追问每次都必须重复 `@机器人`（`v0.2.0` 新增痛点）**：
   - 在默认“需 `@` 或唤醒词才回复”的群聊模式下，机器人刚回复完某位成员（尤其是亲密伴侣），对方紧接着补一句追问或发一张图时，若未再次显式 `@机器人` 会被宿主直接忽略；而若盲目开启全群免 `@` 响应，又会频繁误打扰群友间的正常闲聊。

### 核心解决思路
- **真实群号共享键**：绕开 `unique_session` 对 `session_id` / `UMO` 的改写，使用 `f"{platform_id}:{group_id}"` 作为全群共享缓冲区主键。
- **非破坏性环形缓冲 + 按 `UMO` 增量游标**：全群共享一个定长 `collections.deque`（只追加、不弹空），每个隔离会话 `UMO` 独立维护已读序号 `seq`，兼顾全群视野、多人并发隔离与零重复 Token 浪费。
- **身份判定前置且显式**：在代码层以平台真实 `event.get_sender_id()` 做精确匹配，于每次 `on_llm_request` 显式注入高权重 `<system_reminder>` 身份结论，并对群消息中的 `@` 提及同步标注身份/外号。
- **两级漏斗免唤醒续聊（`v0.2.0` 新增，默认关闭）**：
  - **第一级（功能 2 — 连续对话粘性窗口 + 硬规则漏斗）**：纯内存按 `(group_key, sender_id)` 追踪机器人最近一次回复的单调时间戳与连续续聊轮次；在时间窗口与最大连聊轮次内，按确定短路顺序过滤已唤醒消息、命令、范围外角色、`@全体`/`@他人`、回复他人、自定义排除前缀与无意义纯标点/空文本（允许纯图片追问）。
  - **第二级（功能 3 — 可选轻量小模型意图门禁）**：当第一级通过且开启 `followup_intent_gate_enable` 时，通过宿主指定轻量模型提供商以无状态方式（`persist=False`、`request_max_retries=1`、带 `asyncio.wait_for` 超时控制）执行极简 `YES`/`NO` 二分类判定，精准放行真实追问并拦截群友间闲聊插话。

---

## 2. 架构风格选型：Clean Layered / Hexagonal-lite

针对轻量级独立 AstrBot 插件（单插件目录、7~9 个高内聚模块、运行态零重型第三方依赖、要求 100% 纯本地离线可测）的项目特征，采用 **Clean Layered / Hexagonal-lite（清晰分层 + 轻量六边形端口隔离）** 架构风格。

### 选型理由
1. **彻底隔离宿主运行时依赖**：通过将所有 `astrbot.*` 导入严格收拢在最外层适配器 `main.py`，整个 `core/` 包可在无 AstrBot 安装包、无在线 QQ 连接的本地环境中完成全部单元测试、静态类型检查与边界审计。
2. **避免过度工程化**：相比重型 DDD/CQRS 或多层抽象工厂，仅在确有跨层解耦与未来替换需求处引入轻量 `typing.Protocol`（`GroupBufferPort`、`IdentityLookupPort` 与 `FollowupTrackerPort`），保持代码直观可读、单文件单一职责。
3. **天然支持波次并行研发**：Layer 1 冻结数据契约与端口后，Layer 2 与 Layer 3 的核心模块只需面对稳定的 DTO 与 Protocol，可安全并行开发而无合并冲突。

---

## 3. 分层结构与依赖方向

系统自内向外严格划分为 **4 层**，依赖方向**严格单向向内**（外层依赖内层，内层对宿主完全无感知）：

| 层级 | 模块路径 | 职责定位 | 允许的依赖 |
|---|---|---|---|
| **Layer 1：契约与端口层** | `core/models.py` | 导出 `CONTRACT_VERSION = "1.2"` 与全部 10 个 `slots=True` 不可变核心模型/DTO（含预渲染行、O(1) 派生索引及 `v1.2` 续聊/意图门禁 DTO） | 仅 Python 3.11+ 标准库 |
| **Layer 1：契约与端口层** | `core/ports.py` | 定义跨层 `Protocol`（`GroupBufferPort`、`IdentityLookupPort`、`FollowupTrackerPort`）与静态类型标注用 `TextPartLike` 协议（均严禁 `@runtime_checkable`） | Python 标准库、`core/models.py` |
| **Layer 2：纯领域服务层** | `core/config.py` | 将宿主原始配置映射解析为不可变 `PluginSettings`（27 项冻结键），提供原始配置指纹计算（`compute_config_fingerprint`）、快照缓存（`ConfigSnapshotCache`）及 O(1) 群白黑名单判定 | Python 标准库、`core/models.py` |
| **Layer 2：纯领域服务层** | `core/identity.py` | 基于真实 `sender_id` 与 O(1) `partner_id_set` 判定发送者角色（伴侣/已备注群友/普通群友），实现 `IdentityLookupPort` | Python 标准库、`core/models.py`、`core/ports.py` |
| **Layer 2：纯领域服务层** | `core/buffer.py` | 维护按 `group_key` 隔离的全群环形缓冲、双层有界 LRU 游标表、O(1)/O(k) 增量读取与 `peek_recent` 只读切片，实现 `GroupBufferPort` | Python 标准库、`core/models.py`、`core/ports.py` |
| **Layer 2：纯领域服务层** | `core/followup.py` | **（`v1.2` 新增）** 维护按 `(group_key, sender_id)` 隔离的双层有界 LRU 连续对话粘性窗口（`FollowupTracker`，实现 `FollowupTrackerPort`），并提供功能 2 纯内存硬规则漏斗（`evaluate_followup_candidate`、`is_meaningless_text`）及功能 3 极简意图门禁提示词构建与容错解析（`build_intent_gate_prompt`、`parse_intent_gate_answer`） | **仅** Python 标准库、`core/models.py`、`core/ports.py`（**严禁** `import astrbot`，**严禁**导入同层具体模块如 `core/buffer.py` 或 Layer 3 `core/prompt_builder.py`） |
| **Layer 3：宿主无关渲染与策略层** | `core/formatter.py` | 清洗、归一化、过滤与预算感知早停截断消息组件链，输出 `NormalizedMessage`；通过鸭子类型读取组件属性，零 AstrBot 导入 | Python 标准库、`core/models.py`、`core/ports.py` |
| **Layer 3：宿主无关渲染与策略层** | `core/prompt_builder.py` | 消费预渲染行拼装 `<system_reminder>` 身份块与全群背景块，输出 `PromptBlocks` 并定位内置 `group_icl` 待剥离索引；通过 `getattr` 读取 `.text`，零 AstrBot 导入 | Python 标准库、`core/models.py`、`core/ports.py` |
| **Layer 4：唯一宿主适配器与装配根** | `main.py` | 唯一允许导入 `astrbot.*` 的入口模块；注册 3 个生命周期钩子（Hook 1 升级为 `AsyncIterator[ProviderRequest]`），管理不可变 `_CompiledRuntime`、无状态渲染单例、`GroupRingBuffer`、`FollowupTracker` 及 `(group_key, sender_id)` `in_flight` 防重入集合，完成宿主对象↔DTO 适配、功能 3 宿主提供商推理委派、异常隔离与热生效，**零核心领域业务逻辑** | `astrbot.*`、Python 标准库、`core/*` |

> **关于 `core/__init__.py`**：仅作为包声明及可选公共符号重导出文件，同样受 `core/` 全量红线约束（严禁导入 `astrbot.*` 或 `main`）。

### 分层与依赖方向图

```mermaid
flowchart TD
    subgraph L4["Layer 4: Host Adapter and Composition Root"]
        MAIN["main.py (Only astrbot.* module, _CompiledRuntime, Singletons, in_flight)"]
    end

    subgraph L3["Layer 3: Host-Agnostic Rendering and Policy"]
        FMT["core/formatter.py (MessageFormatter)"]
        PB["core/prompt_builder.py (PromptBuilder)"]
    end

    subgraph L2["Layer 2: Pure Domain Services"]
        CFG["core/config.py (parse_plugin_settings, ConfigSnapshotCache)"]
        IDN["core/identity.py (IdentityResolver)"]
        BUF["core/buffer.py (GroupRingBuffer)"]
        FLW["core/followup.py (FollowupTracker, Hard Rules, Intent Gate)"]
    end

    subgraph L1["Layer 1: Contracts and Ports (Zero Host Dependency)"]
        PORTS["core/ports.py (GroupBufferPort, IdentityLookupPort, FollowupTrackerPort)"]
        MODELS["core/models.py (CONTRACT_VERSION 1.2, 10 Slotted Frozen DTOs)"]
    end

    MAIN --> FMT
    MAIN --> PB
    MAIN --> CFG
    MAIN --> IDN
    MAIN --> BUF
    MAIN --> FLW
    MAIN --> PORTS
    MAIN --> MODELS

    FMT --> PORTS
    FMT --> MODELS
    PB --> PORTS
    PB --> MODELS

    CFG --> MODELS
    IDN --> PORTS
    IDN --> MODELS
    BUF --> PORTS
    BUF --> MODELS
    FLW --> PORTS
    FLW --> MODELS

    PORTS --> MODELS
```

---

## 4. 显式依赖与架构红线表（可自动化检查）

以下红线必须在 Wave 0 落地为 `tests/test_architecture_boundaries.py`（基于 Python `ast` 静态扫描与正则审计），并在后续每个波次（含 Wave 5 `v0.2.0` 增量）的本地门禁中强制 100% 通过：

| 编号 | 红线规则 | 违规判定方式（自动化检查） | 严重级别 |
|---|---|---|---|
| `RL-01` | **`core/` 零 AstrBot 导入** | AST 遍历 `core/**/*.py`（含 `core/followup.py`），若出现任何 `import astrbot` 或 `from astrbot... import ...`（含延迟导入与 `TYPE_CHECKING` 之内/之外的所有导入；为彻底解耦，`core/` 全文件包括 `TYPE_CHECKING` 亦禁止导入 `astrbot`）则失败 | 阻断 |
| `RL-02` | **`core/models.py` 仅标准库** | AST 遍历 `core/models.py`，仅允许导入 Python 3.11+ 标准库模块（可通过 `sys.stdlib_module_names` 校验） | 阻断 |
| `RL-03` | **`core/ports.py` 仅标准库 + `models`** | AST 遍历 `core/ports.py`，仅允许标准库及 `core.models` / `.models` | 阻断 |
| `RL-04` | **禁止逆向、跨层与同层具体耦合** | Layer 2（`config.py` / `identity.py` / `buffer.py` / `followup.py`）禁止导入 Layer 3 或 `main`，且 `core/followup.py` 仅允许导入标准库 + `{core.models, core.ports}`、严禁导入同层具体模块（如 `core.buffer` / `core.config` / `core.identity`）或 Layer 3（`core.formatter` / `core.prompt_builder`）；Layer 3（`formatter.py` / `prompt_builder.py`）禁止导入 Layer 2 具体实现类或 `main` | 阻断 |
| `RL-05` | **零循环依赖** | 基于 AST 构建模块导入有向图，执行环检测（DFS/拓扑排序），存在任意环即失败 | 阻断 |
| `RL-06` | **零直接磁盘/网络 I/O（`v0.2.0` 延续）** | AST 检查 `core/**/*.py` 与 `main.py`，严禁调用内置 `open()`、`pathlib` 写盘方法，以及导入任意磁盘/网络 I/O 模块（共 17 个禁用库，如 `sqlite3` / `requests` / `httpx` / `aiohttp` / `urllib` / `socket` 等）。**功能 3 意图门禁口径**：严禁插件自行发起 HTTP/网络请求，仅允许在 Layer 4 通过宿主 `self.context.get_provider_by_id(...)` 委派模型推理，且强制 `persist=False`、`request_max_retries=1` 并受 `asyncio.wait_for(..., timeout=...)` 超时控制 | 阻断 |
| `RL-07` | **严禁阻断主事件流** | AST 检查 `main.py` 及全部源码，禁止调用 `stop_event()`（如 `event.stop_event()`） | 阻断 |
| `RL-08` | **私聊 ↔ 群聊零记忆互通** | `on_llm_request` 非群聊分支禁止读写 `GroupRingBuffer` 与 `FollowupTracker`；通过离线 E2E 测试验证私聊场景下 `buffer` 调用次数为 `0` | 阻断 |
| `RL-09` | **多群严格隔离** | 缓冲与粘性窗口主键均强制为 `f"{platform_id}:{group_id}"`，通过单元测试验证同平台不同群与不同平台同群号绝不串流 | 阻断 |
| `RL-10` | **强制脱敏与默认安全** | 正则扫描全仓库（代码、配置 Schema、文档、测试）禁止出现 32 位十六进制 OpenID、`partner_ids` 在 `_conf_schema.json` 中默认必须为 `[]`、`followup_enable` / `followup_intent_gate_enable` 默认必须为 `false`、`followup_intent_provider_id` 默认必须为 `""`、禁止硬编码真实服务器路径与凭据 | 阻断 |
| `RL-11` | **非侵入宿主资产** | 源码中禁止写入/修改 AstrBot 宿主目录文件、`cmd_config.json` 或人设 `begin_dialogs` | 阻断 |

---

## 5. 并发安全模型、热路径性能与故障隔离策略

### 5.1 并发安全模型与配置热生效复用
- **单线程事件循环原子性**：AstrBot 运行在单线程 `asyncio` 事件循环中。
- **同步无 `await` 临界区**：`GroupRingBuffer` 的全部读写操作（`append_user_message`、`append_bot_reply`、`fetch_delta`、`peek_recent`、`reset_cursor`、`resize`）与 `FollowupTracker` 的全部状态操作（`get_state`、`mark_bot_replied`、`clear_user`、`clear_group`、`now`）均为**纯内存同步方法（不含任何 `await` 或线程切换）**。在单线程协程调度下，一次方法调用内的状态读改写天然具备原子性，无需引入 `asyncio.Lock` 避免锁竞争与死锁风险。
- **功能 3 跨 `await` 无锁快照与 `(group_key, sender_id)` 并发防重入（`v1.2` 新增）**：
  - 功能 3 意图门禁需要执行异步挂起调用 `await asyncio.wait_for(provider.text_chat(...), timeout=...)`（以及主模型触发前的异步会话查询与图片路径转换）。**跨越 `await` 期间严禁持有任何缓冲锁**；近期群记录通过 `buffer.peek_recent(...)` 在挂起前同步拷贝为独立只读 `list[GroupRecord]` 快照，确保挂起期间其他群消息的入队与游标推进不受阻塞。
  - 为防止同一群内同一用户在极短时间内连发多条消息并发重入意图门禁或主 LLM（造成并发重复触发、双回复与轮次计数抖动），Layer 4（`main.py`）维护按 **`(group_key, sender_id)`** 粒度的防重入集合 `_followup_in_flight: set[tuple[str, str]]`：进入续聊漏斗前若该键已在集合中则直接短路跳过；否则加入集合，并在 **`try ... finally:`** 块中保证无论正常返回、早退、超时还是抛出异常均无条件释放。
- **原始配置指纹快照缓存（`ConfigSnapshotCache`）+ 不可变 `_CompiledRuntime` 复用（`v1.1` / `v1.2`）**：
  - **归属边界**：`compute_config_fingerprint` 与 `ConfigSnapshotCache` 严格归属 Layer 2 `core/config.py`（仅依赖 Python 标准库与 `core/models.py`）；不可变 `_CompiledRuntime`（装配当前 `PluginSettings` 与对应的 `IdentityResolver` 实例）以及无状态 `MessageFormatter` / `PromptBuilder` 单例复用严格归属 Layer 4 `main.py`。
  - **即刻热生效保障**：`compute_config_fingerprint` 按全部 27 项冻结键递归冻结原始配置值（含将 `list` / `dict` 转为不可变值元组），因此即便 WebUI 在原配置字典上**原地修改 `list`（如增删 `partner_ids`、白黑名单或 `followup_exclude_prefixes`）**，指纹也会在下一条消息即刻失效并触发重新解析与 `_CompiledRuntime` 重建；在配置未变更的 99.9%+ 热路径请求中直接复用既有不可变快照，彻底消除每消息重复 JSON 解析、对象重建与共享可变状态撕裂风险。

### 5.2 热路径性能与有界内存设计原则（`v1.1` / `v1.2`）
1. **O(1) 缓存命中与常量级判别**：
   - 配置解析通过 `ConfigSnapshotCache` 实现未变更时 O(1) 命中；`buffer.resize` 仅在配置确实变更且 `buffer_max_size` 发生变化时触发。
   - `PluginSettings` 派生 `partner_id_set` / `group_whitelist_set` / `group_blacklist_set` 三个只读 `frozenset` 以及 `followup_exclude_prefixes_lower` 只读小写元组，使身份判定、群白黑名单过滤与排除前缀匹配均为低开销热路径；当白黑名单均为空时 `is_group_enabled` 直接 O(1) 早退并跳过 `make_group_key` 拼接。
   - `GroupRingBuffer.fetch_delta` 通过队尾序号比对（`dq[-1].seq <= last_seq`）实现无新消息 O(1) 早退，有增量时通过 `reversed(dq)` 双条件逆序早停将复杂度从 O(N) 降至 O(k)（`k <= max_inject`）。
   - 三钩子遵循最优零分配短路顺序（如 Hook 1 在 `followup_enable=False` 时零额外开销直接 `return` 不 `yield`；Hook 3 首位判定 `_ga_llm_triggered is not True` 立即返回；Hook 2 私聊关闭态首位快退）。
2. **零不必要内存分配**：
   - 全部 **10 个核心 DTO** 强制 `@dataclass(frozen=True, slots=True)`，消除逐实例 `__dict__` 内存开销；
   - `GroupRecord.rendered_line` 在入缓冲构造时预渲染一次、多成员读取及功能 3 意图门禁上下文构造时零 f-string 重拼；
   - `PromptBlocks.injection_texts` 直接返回 0/1/2 元素字面量元组（零中间 `list` 分配）；
   - `MessageFormatter` 使用 C 级单次 `" ".join(text.split())`、6 类静态媒体 O(1) 字典查表、`detect_reset_command` `startswith("/")` O(1) 快拒以及预算感知早停截断；
   - 热路径禁止使用 `@runtime_checkable` 运行时协议 `isinstance` 检查，改用直接 `getattr` + `isinstance(text, str)`；`MessageFormatter` 与 `PromptBuilder` 在 `main.py` 中作为无状态单例复用。
3. **双模块同构有界内存与零后台协程防长期泄漏**：
   - 单群消息缓冲受 `buffer_max_size`（上限 `500`）硬限制；
   - `GroupRingBuffer` 采用双层有界 LRU 游标与群表淘汰机制（默认单群最多 `max_cursors_per_group=512` 个活跃 UMO 游标、全局最多 `max_groups=1024` 个群），自动淘汰最久不活跃条目；
   - **`FollowupTracker`（`v1.2` 新增）** 采用与 `GroupRingBuffer` 同构的**双层有界 LRU**（`max_groups=1024`、`max_users_per_group=512`、`stale_ttl_seconds=600.0`）+ **单调时钟**（`time.monotonic`，免疫系统 NTP 校时回拨）+ **读/写惰性过期清理**，**零后台协程 / 零定时器任务**，彻底杜绝长期运行下的无界内存增长与插件卸载时的协程泄漏风险。

### 5.3 故障隔离策略
- **钩子级异常兜底（Fail-Open）**：插件属于“增强型上下文、身份识别与续聊辅助层”，其异常**绝不允许阻断 AstrBot 正常收发消息或主 LLM 链路**。
- `main.py` 中 3 个钩子入口外层必须包裹 `try ... except Exception:`：
  - 捕获异常后通过 AstrBot 标准 `logger.exception(...)` 记录上下文（仅记录 `group_key` / 钩子名，严禁打印完整敏感正文或全量 OpenID 列表）；
  - 安全返回（不调用 `event.stop_event()`，不破坏已有 `req.extra_user_content_parts`，并保证 `_followup_in_flight` 在 `finally` 中释放）。
- **配置脏值隔离**：`core/config.py` 对每一个配置键独立兜底与范围裁剪；单个配置项（如 `user_profiles_json` 存在语法错误或 `followup_intent_timeout_seconds` 为 `NaN`）降级为安全默认值，不影响其余 26 项配置正常生效。
- **功能 3 意图门禁隔离**：指定的轻量模型提供商缺失、调用超时或抛出异常时，仅记录脱敏警告并按 `followup_intent_fallback_allow` 安全降级，绝不中断正常消息入队或其他插件执行。
- **空 `group_id` / 畸形消息组件隔离**：适配器异常返回空 `group_id` 或未知消息组件时，`main.py` 与 `formatter.py` 均安全跳过或降级，绝不抛出未捕获异常。

---

## 6. 非侵入边界与明确不做项（`v0.2.0`）

### 非侵入与零残留保证
- 严禁修改 AstrBot 核心源码或依赖宿主内部私有 monkey-patch。
- 严禁在插件启动或运行期间修改宿主 `cmd_config.json`（包括 `unique_session`、`group_icl_enable`、`streaming_response` 等）。
- 严禁修改任何人设配置或其 `begin_dialogs`。
- 默认配置保持 `followup_enable=false` 与 `followup_intent_gate_enable=false`，从 `v0.1.0` 升级至 `v0.2.0` **零非预期行为变化**。
- 在 AstrBot WebUI 中禁用或卸载本插件即可实现**零残留瞬时回退**。

### 宿主生命周期约束声明（`v0.2.0`）
- **非流式与流式输出差异**：默认非流式场景下，本插件在 `on_after_message_sent` 钩子中刷新连续对话粘性窗口（并可选回写机器人群回复）。**当 AstrBot v4.30.5 开启 `streaming_response`（流式响应）时，宿主框架不会触发 `after_message_sent` 钩子**，因此流式响应模式下粘性窗口不会被自动刷新。本插件恪守非侵入红线，不对宿主管道实施 monkey-patch 绕过该上游行为。

### 明确不做项（Out of Scope for `v0.2.0`）
- **不做「私聊 ↔ 群聊」跨会话记忆互通**：私聊场景绝不读取也不写入任何群缓冲区或粘性窗口（仅允许在 `inject_identity_reminder` 且 `inject_identity_in_private` 均为 `true` 时注入无状态的身份判定提示）。
- **不做磁盘或数据库持久化**：缓冲数据与粘性窗口状态均纯内存驻留，AstrBot 重启后自然清空，不引入任何磁盘 I/O 与迁移风险。
- **不做按群独立覆写配置**：`v0.2.0` 所有启用的群共用同一份插件配置参数（仅通过白/黑名单控制生效范围）。
- **不内置额外群管理斜杠指令**：`v0.2.0` 专注无感上下文增强与免唤醒续聊，不注册会与宿主或其他插件冲突的自定义命令。
- **不做自动新建隔离会话**：当 `conversation_manager` 中当前用户尚无活跃会话对象时，免唤醒续聊直接安全跳过，不主动创建新会话。

---

## 7. 面向未来的预留扩展点

虽然 `v0.2.0` 坚持最小化与纯内存实现，但分层与端口设计已为以下演进方向预留零侵入扩展路径：

1. **持久化存储替换（基于 `GroupBufferPort` / `FollowupTrackerPort`）**：
   - `main.py` 面向 `GroupBufferPort` 与 `FollowupTrackerPort` 协议装配实现。未来如需支持重启保留最近 N 条群上下文或续聊状态，只需新增实现对应协议的适配器，无需改动 `formatter.py`、`prompt_builder.py`、`followup.py` 核心判定逻辑或钩子主流程。
2. **按群差异化配置（基于 `core/config.py`）**：
   - 未来可在配置 Schema 中新增 `group_overrides_json`，在 `core/config.py` 增加 `resolve_group_settings(base: PluginSettings, group_key: str) -> PluginSettings`，下游模块仍只消费统一 `PluginSettings` 不可变对象。
3. **管理员诊断与动态备注指令（基于 `main.py`）**：
   - 未来如需提供管理员专属指令（如查询当前群缓冲长度、粘性窗口状态或动态更新 `user_profiles_json`），可在 `main.py` 以独立指令处理器接入端口只读方法与宿主配置接口，不影响现有三钩子主链路。
4. **流式输出完成回调适配（待宿主演进）**：
   - 若未来 AstrBot 上游版本为流式响应补充统一的发送完成生命周期钩子，只需在 Layer 4 `main.py` 挂载调用既有 `followup_tracker.mark_bot_replied(...)` 与 `buffer.append_bot_reply(...)`，无需修改任何 `core/` 领域代码。
