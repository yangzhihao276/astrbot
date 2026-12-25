# 05 波次研发手册、本地门禁与发布流程

> **文档归属**：权威设计事实源（SSOT）  
> **插件版本**：`v0.2.0`  
> **契约版本**：`v1.2`（向后兼容 `v1.1` / `v1.0`）  
> **协作规范依赖**：[`../AGENTS.md`](../AGENTS.md)

本文定义 `astrbot_plugin_group_awareness` 从零实现到 `v0.2.0` 增量演进的 **Wave 0~5 研发波次调度**、并行与强串行门禁依赖、本地纯离线质量验证命令清单、基于 `AGENTS.md` 的 AI 派发与只读验收流，以及人工确认后的上线部署与零残留回退流程。

---

## 1. 研发波次总览（Wave 0 ~ Wave 5）

所有实施任务均按依赖关系划分为 **6 个波次**（其中 Wave 0~4 为 `v0.1.0` 基线交付波次，Wave 5 为 `v0.2.0` 增量演进波次），与 `tasks/` 任务树一一对应。只有上游波次的本地离线验收门禁 **100% 通过**，才允许解锁下游波次：

| 波次 | 名称 | 执行模式 | 对应任务目录 | 核心交付物 | 门禁要求 |
|---|---|---|---|---|---|
| **Wave 0** | 工程基座与红线守卫（`v0.1.0` 基线） | **强串行门禁** | [`../tasks/00_wave0_foundation/README.md`](../tasks/00_wave0_foundation/README.md) | `metadata.yaml`、`_conf_schema.json`（17 键冻结）、`pyproject.toml`（`uv` + `ruff` + `pyright` + `pytest`）、`tests/test_architecture_boundaries.py`（AST 边界与脱敏守卫） | 配置 Schema 17 键合规 + 脱敏校验通过 + 工具链与边界守卫可运行 |
| **Wave 1** | 契约冻结与配置解析（`v0.1.0` 基线） | **强串行门禁** | [`../tasks/01_wave1_contracts/README.md`](../tasks/01_wave1_contracts/README.md) | `core/__init__.py`、`core/models.py`（`CONTRACT_VERSION="1.1"` + 6 个 `slots=True` 不可变 DTO + `GroupRecord.rendered_line` + `PluginSettings` O(1) 索引 + `make_group_key`）、`core/ports.py`（`GroupBufferPort` + `IdentityLookupPort` + 静态 `TextPartLike`）、`core/config.py`（含 `compute_config_fingerprint` 与 `ConfigSnapshotCache`）+ 对应离线单测 | 全量静态检查 0 报错 + 脏值/边界/白黑名单/缓存失效单测 100% 通过 + AST 边界测试通过 |
| **Wave 2** | 核心领域与渲染四模块（`v0.1.0` 基线） | **契约冻结后 4 模块并行** | [`../tasks/02_wave2_core_modules/README.md`](../tasks/02_wave2_core_modules/README.md) | 并行实现并单测 4 个独立模块：`core/identity.py`（O(1) `partner_id_set`）、`core/buffer.py`（O(1)/O(k) 增量早退 + 双层有界 LRU + 1 秒时钟缓存）、`core/formatter.py`（C 级空白折叠 + 静态媒体查表 + 预算早停）、`core/prompt_builder.py`（消费 `rendered_line` + 可选 `identity=None`） | 四模块全部独立单测通过 + 无相互越界依赖 + 集成合并后全量门禁 100% 通过 |
| **Wave 3** | 宿主装配与离线 E2E 联调（`v0.1.0` 基线） | **串行集成门禁** | [`../tasks/03_wave3_host_integration/README.md`](../tasks/03_wave3_host_integration/README.md) | `main.py`（唯一允许导入 `astrbot.*` 的三钩子适配器、`_CompiledRuntime` 复用与最优零分配短路顺序）+ 离线仿真 E2E 联调测试 + `tests/test_performance.py` 性能与内存基准门禁 | 全量 `ruff` + `pyright` + `pytest`（含 E2E、AST 边界守卫与性能/内存基准）100% 通过 |
| **Wave 4** | 发布就绪与人工上线交接（`v0.1.0` 基线） | **发布前人工确认门禁** | [`../tasks/04_wave4_release_readiness/README.md`](../tasks/04_wave4_release_readiness/README.md) | 面向运维者的插件使用与排错说明 + 全量离线验收报告 + 基于脱敏模板的部署交接单（**待人工明确确认后再走真实环境部署**） | 离线 5 项全量门禁复验通过 + 脱敏扫描 0 命中 + 人工显式批准上线 |
| **Wave 5** | **`v0.2.0` 增量：连续对话粘性窗口与轻量意图门禁** | **契约升级 → 分层实施 → 串行集成门禁** | [`../tasks/README.md`](../tasks/README.md)（Wave 5 增量任务树） | 权威文档升级至契约 `v1.2`；`metadata.yaml`（`v0.2.0`）与 `_conf_schema.json`（27 项配置键）；`core/models.py`（`CONTRACT_VERSION="1.2"`、10 个 `slots=True` DTO）、`core/ports.py`（`GroupBufferPort.peek_recent`、`FollowupTrackerPort`）、`core/config.py`（27 项解析与指纹）；`core/buffer.py`（`peek_recent` 只读切片）与 `core/followup.py`（`FollowupTracker`、功能 2 硬规则漏斗、功能 3 提示词与容错解析）；`main.py`（Hook 1 异步生成器续聊、`in_flight` 防重入、Hook 3 窗口刷新）；`tests/test_followup.py` + 扩展边界/E2E/性能测试 | 全量 `ruff` + `pyright` + `pytest`（含 `tests/test_followup.py`、AST 边界与脱敏守卫、离线 E2E 与 `tests/test_performance.py` 中 `FollowupTracker` 有界内存与 10 DTO `__slots__` 验证）100% 通过 |

---

## 2. 波次依赖与门禁拓扑图

```mermaid
flowchart TD
    W0["Wave 0: Foundation and AST Guards (Serial Gate)"]
    W1["Wave 1: Contracts, Ports and Config Parser (Serial Gate)"]

    subgraph W2["Wave 2: Core Modules (Parallel after Contract Freeze)"]
        W2A["core/identity.py + tests"]
        W2B["core/buffer.py + tests"]
        W2C["core/formatter.py + tests"]
        W2D["core/prompt_builder.py + tests"]
    end

    G2["Wave 2 Merge and Offline Gate (100% Pass Required)"]
    W3["Wave 3: main.py Host Adapter and Offline E2E (Serial Gate)"]
    W4["Wave 4: v0.1.0 Release Readiness and Docs (Human Approval Gate)"]

    subgraph W5["Wave 5: v0.2.0 Followup Window and Fast Intent Gate"]
        W5A["W5-1: Docs v1.2 + Schema 27 Keys + Models/Ports/Config"]
        W5B["W5-2: core/buffer.py peek_recent + core/followup.py + tests/test_followup.py"]
        W5C["W5-3: main.py Hook 1/3 Integration + E2E + Performance/Bounded Memory Gate"]
        W5A --> W5B --> W5C
    end

    DEPLOY["Human-Confirmed Target Deployment and Live Verification"]

    W0 --> W1
    W1 --> W2A
    W1 --> W2B
    W1 --> W2C
    W1 --> W2D

    W2A --> G2
    W2B --> G2
    W2C --> G2
    W2D --> G2

    G2 --> W3
    W3 --> W4
    W4 --> W5A
    W5C --> DEPLOY
```

---

## 3. 本地离线质量门禁清单

本项目全部研发与测试均在**本地离线环境**完成闭环（不依赖真实 AstrBot 进程、不依赖在线 QQ 连接、无直接磁盘/网络 I/O）。每个波次收口前，必须顺序执行以下标准质量门禁命令且全部退出码为 `0`（其中专项测试在对应测试文件落地后强制执行）：

```bash
# 1. 代码规范与静态缺陷检查（Lint）
uv run ruff check .

# 2. 代码格式一致性校验（Format）
uv run ruff format --check .

# 3. 严格静态类型检查（Type Check）
uv run pyright

# 4. 全量离线单元测试 + AST 架构边界与脱敏守卫测试
uv run pytest -v

# 5. 免唤醒续聊与轻量意图门禁专项核验（v1.2 / Wave 5 新增）
uv run pytest tests/test_followup.py -v

# 6. 性能与内存基准门禁（v1.1 新增，v1.2 扩充 FollowupTracker 有界内存与 10 DTO slots 校验）
uv run pytest tests/test_performance.py -v
```

### 门禁内置自动化红线校验（`tests/test_architecture_boundaries.py`）
作为 `uv run pytest -v` 的核心组成部分，每波自动校验 [`01_architecture_and_boundaries.md`](./01_architecture_and_boundaries.md) 第 4 节全部可自动化红线：
- `core/**/*.py`（含 `core/followup.py`）零 `astrbot` 导入（`RL-01`）；
- `core/models.py` 仅标准库导入（`RL-02`）；
- `core/ports.py` 仅标准库 + `core/models.py`（`RL-03`）；
- 禁止逆向、跨层与同层具体耦合（`core/followup.py` 仅允许标准库 + `{core.models, core.ports}`，严禁导入 `core.buffer` / `core.prompt_builder` 等）与零循环依赖（`RL-04`、`RL-05`）；
- 源码禁止调用 `open()`、`pathlib` 写盘方法、导入 17 个磁盘/网络 I/O 禁用库以及调用 `stop_event()`（`RL-06`、`RL-07`）；
- 全仓库零 32 位十六进制真实 OpenID 与硬编码宿主绝对路径泄露、`_conf_schema.json` 中 `partner_ids` 默认必为 `[]`、`followup_enable` / `followup_intent_gate_enable` 默认必为 `false`、`followup_intent_provider_id` 默认必为 `""`（`RL-10`）。

### Wave 5 专项测试覆盖项（`tests/test_followup.py`，`v1.2` 新增）
- **功能 2 硬规则全路径短路覆盖**：覆盖全部 13 类 `reason`（`disabled`、`already_woken`、`command`、`scope_excluded`、`no_active_window`、`window_expired`、`max_turns_reached`、`mentions_all`、`mentions_other`、`reply_to_other`、`excluded_prefix`、`empty_or_punctuation`、`passed`）；
- **宿主抽取兼容边界**：覆盖 `AtAll` 与 OneBot `At(qq="all")`、`Reply.sender_id`/`qq` 为 `None`/`""`/`0`/`"0"` 时不误判 `reply_to_other`、纯图片放行与纯标点/空白/纯表情语音文件拦截、`is_meaningless_text` 中英文标点矩阵；
- **`FollowupTracker` 行为与隔离**：单调时钟驱动过期、正常唤醒重置 `consecutive_turns=0` 与续聊递进 `+1`、`/reset` & `/new` 同步 `clear_user`、多群与多用户严格隔离、读/写惰性清理与零后台协程；
- **功能 3 意图门禁提示词与容错解析**：`build_intent_gate_prompt` 复用 `rendered_line` 与 `exclude_seq` 去重、`parse_intent_gate_answer` 全量容错矩阵（`YES`/`yes.`/`Yes!`/`"YES"`、`NO`/`no.`/`No!`、含糊句/空串 → `intent_unparseable` 且永不走 `fallback_allow`）；
- **Hook 1/3 宿主集成边界**：`followup_enable=False` 零额外开销不 `yield`、防双回复（`_has_send_oper`/`is_stopped`）、`(group_key, sender_id)` `in_flight` 并发防重入与 `finally` 释放、`conversation` 缺失跳过不新建、`Image.convert_to_file_path()` 单图失败容错、Provider 缺失/超时/异常按 `followup_intent_fallback_allow` 降级、`record_bot_replies=False` 时 Hook 3 仍正常刷新粘性窗口。

### 性能与内存基准门禁覆盖项（`tests/test_performance.py`，`v1.1` / `v1.2`）
专项性能与内存基准测试必须覆盖以下 **7 类硬性断言**：
1. **配置快照缓存命中加速比**：对比 `ConfigSnapshotCache.get_or_parse`（27 项冻结键）缓存命中路径与冷调用 `parse_plugin_settings` 的相对加速比（消除重复 JSON 解析与校验开销），同时验证原地修改 `list`（如 `partner_ids` 或 `followup_exclude_prefixes`）后即刻失效重解析；
2. **`N=500` 环形缓冲 O(1)/O(k) 增量切片加速比**：在单群满载 `buffer_max_size=500` 场景下，验证空增量 O(1) 早退与小增量 `reversed(dq)` 逆序早停相对全表线性扫描的加速比；
3. **100KB 巨消息预算感知早停加速比**：构造 100KB 超长刷屏文本（含尾部媒体组件场景），验证预算感知早停相对全量空白折叠清洗的加速比，且截断结果文本与 `has_media` 语义 100% 准确；
4. **Hook 3 非 LLM 事件零分配短路加速比**：针对不带 `_ga_llm_triggered is True` 的高频非 LLM 回执事件，验证首位短路路径相对完整群回复处理路径的加速比与零配置/缓冲访问；
5. **核心 DTO `__slots__` 守卫（`v1.2` 扩展至 10 个）**：断言全部 **10 个核心 DTO**（`UserProfile`、`SenderIdentity`、`GroupRecord`、`PluginSettings`、`NormalizedMessage`、`PromptBlocks`、`FollowupState`、`FollowupCandidateInput`、`FollowupDecision`、`IntentGateDecision`）均声明 `__slots__` 且实例不含 `__dict__`；
6. **超限 UMO LRU 内存上限断言（`GroupRingBuffer`）**：模拟远超 `max_cursors_per_group`（`512`）与 `max_groups`（`1024`）的大规模会话/群涌入，断言内部游标表与群表条数严格不突破配置上限，且活跃条目准确保留、最久不活跃条目按 LRU 顺序确定淘汰；
7. **`FollowupTracker` 双层有界 LRU 与惰性过期内存验证（`v1.2` 新增）**：模拟远超 `max_groups=1024` 与单群 `max_users_per_group=512` 的大规模群/用户状态写入，以及单调虚拟时钟推进超过 `stale_ttl_seconds=600.0` 后的读/写惰性清理，断言内部群表与单群用户表条目数严格不突破上限、过期状态及时回收且零后台协程创建。

---

## 4. AI 协作派发与只读验收流程（对齐 `AGENTS.md`）

为防止上下文膨胀、越权修改与设计偏离，实施阶段必须严格遵守 [`../AGENTS.md`](../AGENTS.md) 的职责分离流程：

### 4.1 角色分工
- **主会话（规划、统筹与只读验收）**：
  - 负责读取波次计划、拆解并派发子任务、统筹并行波次合并进度、对子代理交付结果进行**只读复核**，以及在门禁通过后向用户汇报决策点。
  - **禁止**在顶层主会话中跳过委派直接编写源码或执行构建测试命令。
- **执行子代理（检索、编码与验证）**：
  - 只读检索类任务优先使用内置只读子代理（`TypeName: "research"`）；
  - 编码、配置修改与门禁执行任务使用写权限执行子代理（关闭子代理再委派能力，严禁递归套娃），并严格限定在任务书声明的文件读写范围内执行。

### 4.2 派发五要素与工作区隔离
每次派发执行子代理的任务书必须显式写明 **5 项要素**：
1. 任务目标与背景（指向 `docs/` 具体章节与 `tasks/` 对应任务书）；
2. 允许读取/修改的文件范围（及禁止触碰边界）；
3. 前置依赖与契约红线约束；
4. 预期交付物清单；
5. 本地离线验收命令与通过标准（及回报要求）。

**并发工作区隔离策略**：
- **Wave 0 / Wave 1 / Wave 3 / Wave 4（串行波次）**：使用 `Workspace: "inherit"` 顺序推进。
- **Wave 2（四模块并行波次）**：4 个写子代理各自独占单一模块文件及其专属单测文件（零文件交集），并使用 `Workspace: "share"`（或 `"branch"`）隔离各自工作副本，待全部完成后统一集成并运行 Wave 2 汇总门禁。
- **Wave 5（`v0.2.0` 增量波次）**：先串行冻结 `docs/` 契约与 Layer 1/2 共享定义，再将无文件冲突的 `core/followup.py` 与 `core/buffer.py`（`peek_recent`）按需串行或工作区隔离并行实施，最后串行集成 `main.py` 并通过全量离线门禁。

### 4.3 只读验收与 Bug 修复闭环
1. **只读验收**：子代理汇报交付文件路径、验证命令输出与通过结论后，主会话通过只读查看核对契约一致性与边界合规性；如发现缺陷，继续派发执行子代理修复（或通过 `send_message` 复用原执行子代理上下文）。
2. **Bug 修复流程（遵守 `AGENTS.md` 第 5 节）**：
   - 实施或联调阶段一旦定位到代码或测试 Bug，先在项目 GitHub Issues 创建对应 Issue（写明现象、复现步骤、根因及验收标准）并关联当前会话；
   - 修复提交的 commit message 必须引用对应 Issue（例如 `Fixes #<编号>`）。

---

## 5. 人工确认后上线部署与零残留回退流程

本插件严禁在未经人工明确确认的情况下直接操作线上服务器。离线全量门禁全部绿灯后，按以下流程交接给运维人员或经人工批准后执行部署：

### 5.1 部署交接与上线步骤
详细的可复制部署交接清单模板见 [`../templates/deployment_handover.example.md`](../templates/deployment_handover.example.md)。核心步骤如下：

1. **打包或同步纯净插件目录**：仅复制插件运行所需文件（`metadata.yaml`、`_conf_schema.json`、`main.py`、`core/`、`README.md`），严禁同步 `.venv/`、`__pycache__/`、`.pytest_cache/` 或含敏感信息的本地临时文件。
2. **放置到目标宿主插件目录**：部署至 `<SERVER_HOST>` 上的 `<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/`。
3. **WebUI 重载与可视化配置**：
   - 登录 AstrBot WebUI → **插件管理** → 刷新/重载插件，确认插件状态正常且日志无报错；
   - 进入本插件配置页，按需填写实际环境参数（`partner_ids` 填入 `<PARTNER_OPENID>`、`bot_display_name` 填入 `<BOT_DISPLAY_NAME>`、可选配置 `user_profiles_json` 与群白/黑名单），保存后热生效；
   - （`v0.2.0` 可选）`followup_enable` 默认关闭（升级零影响）；如需开启免唤醒连续对话，可打开 `followup_enable`、按需配置 `followup_scope` / `followup_window_seconds` / `followup_max_turns` / `followup_exclude_prefixes`，并可选开启 `followup_intent_gate_enable` 且在 WebUI 下拉直选 `<FAST_INTENT_PROVIDER_ID>`。
4. **线上实测验收**：
   - **场景 1（身份强识别）**：伴侣账号在目标群呼叫机器人，核查请求日志/对话事件记录，确认已注入 `[身份强识别]` 且准确判定为伴侣身份；使用非伴侣账号改同名昵称发言，确认仍判定为普通群友。
   - **场景 2（全群共享视野且隔离不串人）**：群友 A 发言并获得回复后，伴侣或群友 B 紧接着发言，确认机器人知晓 A 刚说的内容以及自身刚对 A 的回复，且 A 与 B 的独立对话历史互不串台。
   - **场景 3（防重复注入与 `/reset` 恢复）**：核查发送给 LLM 的 `extra_user_content_parts`，确认未同时出现内置残缺群背景与本插件群背景；执行 `/reset` 后发新消息，确认自动回补最近 `initial_inject_messages` 条群背景并同步清除连续对话粘性窗口。
   - **场景 4（`v0.2.0` 免唤醒连续对话与轻量意图门禁，开启 `followup_enable` 且宿主处于默认非流式模式时）**：机器人回复目标用户后，在窗口内不 `@` 直接追问或发纯图片，确认自然触发续聊；发送 `@他人`、引用回复他人、命中排除前缀、超窗或超轮次时确认准确拦截；若开启功能 3 意图门禁，确认群友间闲聊被轻量小模型返回 `NO` 拦截而不误打扰。
5. **可选人工优化（插件不自动改动）**：
   - 稳定运行后，运维者可自行决定是否在 AstrBot WebUI 手动关闭内置 `group_icl_enable` 以节省内置模块的无用内存维护；
   - 如需调整机器人对陌生群友的初始语气，可自行在 WebUI 调整人设 `begin_dialogs`。

### 5.2 零残留瞬时回退方案
由于本插件严格遵守非侵入红线（零宿主源码改动、零 `cmd_config.json` 改动、零 `begin_dialogs` 改动、零磁盘数据写入），如上线后遇到任何异常，可通过以下任一方式**秒级零残留回退**：

1. **方式一（WebUI 软回退，推荐）**：
   - 仅需关闭免唤醒续聊时，在插件配置中将 `followup_enable` 设为 `false` 立即热生效回退至 `v0.1.0` 行为；需停用全部功能时将 `enabled` 设为 `false`，或在 **插件管理** 中点击**禁用**本插件。
2. **方式二（目录级彻底回退）**：
   - 在 `<SERVER_HOST>` 移除 `<ASTRBOT_PLUGINS_DIR>/astrbot_plugin_group_awareness/` 目录并在 WebUI 重载插件即可恢复至安装前完全一致的状态。
