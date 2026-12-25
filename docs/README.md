# 权威架构与契约文档总览（Single Source of Truth）

> **所属项目**：`astrbot_plugin_group_awareness`（AstrBot v4.30.5 群聊共享视野、身份强识别与免唤醒续聊插件）  
> **文档状态**：蓝图冻结版（Contract-First）  
> **插件版本**：`v0.2.0`  
> **契约版本**：`v1.2`（向后兼容 `v1.1` / `v1.0`，对应 `core/models.py` 中的 `CONTRACT_VERSION = "1.2"`）

本目录（`docs/`）是 `astrbot_plugin_group_awareness` 项目的**单一事实源（Single Source of Truth, SSOT）**。所有架构分层、依赖红线、数据结构、配置 Schema、模块接口、AstrBot 钩子时序、提示词渲染规则以及研发波次门禁均以本目录文档为准。

> **职责边界声明**：本目录只存放**权威设计事实源**；实施任务拆解位于 [`../tasks/`](../tasks/README.md)，部署交接脱敏模板位于 [`../templates/`](../templates/deployment_handover.example.md)，AI 协作分工规范位于 [`../AGENTS.md`](../AGENTS.md)。

> **`v1.1` 高性能向后兼容升级要点**：在 100% 保持既有功能语义、17 项配置键、`<system_reminder>` 渲染文案与 `RL-01~RL-11` 红线不变的前提下，新增全 DTO `slots=True` 与 `GroupRecord.rendered_line` 预渲染、`PluginSettings` O(1) `frozenset` 派生索引、`ConfigSnapshotCache` + `_CompiledRuntime` 热路径复用、`GroupRingBuffer` O(1)/O(k) 增量早退与有界 LRU 游标淘汰、`MessageFormatter` C 级空白折叠与预算早停截断、三钩子零分配短路顺序，以及本地离线性能与内存基准门禁（`uv run pytest tests/test_performance.py -v`）。

> **`v1.2`（插件 `v0.2.0`）两级漏斗免唤醒续聊升级要点**：在 100% 向后兼容 `v1.1`（既有 17 项配置、`followup_enable` 默认关闭零行为变化、既有 `<system_reminder>` 文案与 `RL-01~RL-11` 红线不变）的前提下，新增**功能 2（连续对话粘性窗口 + 纯内存硬规则过滤）**与**功能 3（可选轻量小模型无状态意图门禁）**：新增 Layer 2 纯领域模块 `core/followup.py`、端口 `FollowupTrackerPort` 与 `GroupBufferPort.peek_recent`、扩展 10 项 `followup_*` 配置键（合计 27 项冻结配置）与 4 个 `slots=True` 不可变 DTO（合计 10 个核心 DTO）、Hook 1 升级为 `AsyncIterator[ProviderRequest]` 异步生成器并引入 `(group_key, sender_id)` 并发防重入、Hook 3 刷新粘性窗口（解耦于 `record_bot_replies`），并增补意图门禁提示词规范与 Wave 5 离线门禁。

---

## 1. 权威文档索引

| 编号 | 文档 | 核心关注点 | 主要读者 |
|---|---|---|---|
| `01` | [`01_architecture_and_boundaries.md`](./01_architecture_and_boundaries.md) | 问题根因、Clean Layered / Hexagonal-lite 分层选型（含 Layer 2 `core/followup.py`）、Mermaid 依赖图、可自动化检查的依赖红线表（含 `RL-06` 宿主委派口径）、`ConfigSnapshotCache` + `_CompiledRuntime` 热路径复用、功能 3 跨 `await` 无锁与 `in_flight` 防重入、`FollowupTracker` 双层有界 LRU、故障隔离与非侵入约束（含流式输出上游限制） | 架构评审者、所有研发 Agent |
| `02` | [`02_data_and_config_contracts.md`](./02_data_and_config_contracts.md) | `CONTRACT_VERSION = "1.2"`、10 个核心 `slots=True` 不可变 DTO（含 `FollowupState`、`FollowupCandidateInput`、`FollowupDecision`、`IntentGateDecision` 与 `PluginSettings` 派生索引）、`RoleType` / `FollowupScopeType`、`group_key` 规范、`_conf_schema.json` 27 项冻结键与脏值校验裁剪规则、`metadata.yaml`（`v0.2.0`）契约、强制脱敏规范（含 `<FAST_INTENT_PROVIDER_ID>`） | Wave 0 / Wave 1 / Wave 2 / Wave 5 研发 Agent |
| `03` | [`03_interface_and_hook_contracts.md`](./03_interface_and_hook_contracts.md) | 跨层 Protocol（`IdentityLookupPort`、`GroupBufferPort` 含 `peek_recent`、`FollowupTrackerPort`、`TextPartLike`，均严禁 `@runtime_checkable`）、`core/followup.py` 与全核心类公开接口签名、功能 2 硬规则短路顺序与 Layer 4 抽取规范、Hook 1 异步生成器续聊触发与 Hook 3 窗口刷新时序、`/reset` 与 `/new` 双保险同步清理 | Wave 1 / Wave 2 / Wave 3 / Wave 5 研发 Agent |
| `04` | [`04_prompt_and_interaction_spec.md`](./04_prompt_and_interaction_spec.md) | 全消息组件归一化与 6 类媒体 O(1) 查表、C 级空白折叠与预算感知早停截断、`@` 提及身份增强、斜杠指令快拒、三类发送者 `<system_reminder>` 脱敏模板、基于 `rendered_line` 的全群共享背景块模板、内置 `group_icl_enable` 精准剥离规范、第 7 节轻量小模型意图门禁提示词模板与 `parse_intent_gate_answer` 容错矩阵 | `formatter.py` / `prompt_builder.py` / `followup.py` 研发与验收人员 |
| `05` | [`05_wave_development_handbook.md`](./05_wave_development_handbook.md) | Wave 0~5 研发波次划分（含 Wave 5 `v0.2.0` 续聊与意图门禁增量）、并行/串行强门禁依赖图、本地离线质量与性能基准门禁清单（含 `tests/test_followup.py`、`tests/test_performance.py` 及 `FollowupTracker` 有界内存验证）、基于 `AGENTS.md` 的 AI 派发与只读验收流、人工确认上线与零残留回退流程 | 主会话统筹者、执行子代理、运维发布者 |

---

## 2. 推荐阅读顺序

按角色与当前所处波次，推荐以下最小上下文阅读路径（避免无关文件噪音）：

1. **首次接手 / 全局评审**：
   `01_architecture_and_boundaries.md` → `02_data_and_config_contracts.md` → `03_interface_and_hook_contracts.md` → `04_prompt_and_interaction_spec.md` → `05_wave_development_handbook.md`
2. **Wave 0（清单、Schema、工具链与红线守卫）**：
   `01`（第 3~4 节）+ `02`（第 4~6 节）+ `05`（第 1~3 节）
3. **Wave 1（契约、端口与配置解析）**：
   `01`（第 2~3 节）+ `02`（全文）+ `03`（第 1~2 节）
4. **Wave 2（核心领域与渲染四模块并行）**：
   - `identity.py`：`02`（第 2、4 节）+ `03`（第 2.2 节）
   - `buffer.py`：`01`（第 5 节）+ `02`（第 2~3 节）+ `03`（第 2.3、5 节）
   - `formatter.py`：`02`（第 2 节）+ `03`（第 1、2.4 节）+ `04`（第 1~3 节）
   - `prompt_builder.py`：`02`（第 2 节）+ `03`（第 2.5 节）+ `04`（第 4~6 节）
5. **Wave 3（宿主装配与离线 E2E 联调）**：
   `01`（第 3、5 节）+ `03`（全文）+ `04`（第 6 节）
6. **Wave 4（发布验收与上线交接）**：
   `01`（第 6 节）+ `05`（全文）+ [`../templates/deployment_handover.example.md`](../templates/deployment_handover.example.md)
7. **Wave 5（`v0.2.0` 增量：连续对话粘性窗口与轻量意图门禁）**：
   `01`（第 3~6 节）+ `02`（第 1~2、4~6 节）+ `03`（第 1~2.6、3~6 节）+ `04`（第 7 节）+ `05`（第 1~3 节）

---

## 3. 文档变更治理规则

为防止设计漂移（Design Drift）与多处文档口径冲突，所有变更必须严格遵循以下闭环治理规则：

1. **先事实源，后任务树，再代码**：
   - 任何涉及分层边界、数据模型字段、配置 Schema 键名/默认值/取值范围、模块公开签名、钩子优先级或提示词格式的变更，**必须先更新本目录对应文档**；
   - 同步更新 `tasks/` 中受影响波次的任务书与验收标准；
   - 最后才允许派发执行子代理修改代码与单元测试。
2. **契约版本管控（SemVer for Contracts）**：
   - **主版本升级（如 `1.x` → `2.0`）**：删除/重命名冻结字段、修改公开签名破坏兼容性、变更 `group_key` 或既有冻结配置键语义；必须重新冻结契约并触发全量下游回归。
   - **次版本升级（如 `1.0` → `1.1` → `1.2`）**：纯向后兼容的新增可选字段/派生索引/默认关闭的新配置键、热路径缓存与性能基准门禁约定、或新增扩展端口与纯领域模块（如 `FollowupTrackerPort`、`core/followup.py`）。
   - **文档勘误（不升契约版本）**：补充示例、修正笔误、细化边界说明且不改变既有契约语义。
3. **单一归属原则**：
   - 每类事实只在一份主文档中定义权威表格（例如：27 项配置契约归属 `02`，三大钩子时序归属 `03`，提示词与意图门禁模板归属 `04`），其他文档仅作摘要引用与交叉链接，禁止复制粘贴造成双份维护。
4. **强制脱敏门禁**：
   - 严禁在本目录或仓库任意文件中写入真实 32 位十六进制 OpenID、真实个人昵称/外号/人设名、真实群号、真实模型提供商 ID、真实服务器 IP/绝对路径或凭据；一律使用 `02_data_and_config_contracts.md` 第 6 节定义的脱敏占位符。
