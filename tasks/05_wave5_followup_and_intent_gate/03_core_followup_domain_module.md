# 子任务书 `T5.3`：自然追问粘性窗口与意图门禁纯领域模块（`core/followup.py`）

## 1. 任务元信息

- **任务 ID**：`T5.3`
- **所属波次**：Wave 5（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：可并行（与 `T5.2` 文件范围完全互斥；多写并行时须采用工作区隔离）
- **建议子代理角色**：`Followup Domain Core Implementer`
- **权威契约与规范引用**：
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（`FollowupTrackerPort`、`FollowupTracker` 双层 LRU + TTL 清理、`is_meaningless_text`、`evaluate_followup_candidate`、`build_intent_gate_prompt`、`parse_intent_gate_answer` 精确签名与语义）
  - [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)（追问规则边界、纯图片放行/纯媒体拦截策略与意图门禁 Prompt 模板及解析口径）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（`FollowupState`、`FollowupCandidateInput`、`FollowupDecision`、`IntentGateDecision` 与 27 项 `PluginSettings` 字段语义）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（`core.followup` 依赖边界与纯标准库红线）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：新建纯 Python 标准库核心领域模块 `core/followup.py`（仅依赖 stdlib + `core.models` + `core.ports`），完整实现自然追问粘性窗口状态追踪器 `FollowupTracker`、无意义文本判定 `is_meaningless_text`、追问候选规则评估器 `evaluate_followup_candidate`、轻量 LLM 意图门禁提示词构造器 `build_intent_gate_prompt` 与响应解析器 `parse_intent_gate_answer`，并编写全分支纯离线单元测试 `tests/test_followup.py`。
- **不在范围内**：不修改 `core/models.py`、`core/ports.py`、`core/config.py`、`core/buffer.py`（后两者归并行任务 `T5.2`）；不调用任何网络或 AstrBot 运行时 Provider API（宿主调用归 `T5.4` 的 `main.py`）。

---

## 3. 前置依赖

- **阻塞前置**：`T5.1`（[01_contracts_schema_and_boundary_guard.md](./01_contracts_schema_and_boundary_guard.md)）100% 通过验收，`core/models.py`（4 个追问/门禁 DTO 与 `PluginSettings` 扩展字段）、`core/ports.py`（`FollowupTrackerPort`）与 `tests/test_architecture_boundaries.py`（`core.followup` 边界白名单）已冻结就位。
- **最小上下文读取清单**：本任务书、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、[../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md)、`core/models.py`、`core/ports.py`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/05_wave5_followup_and_intent_gate/03_core_followup_domain_module.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `docs/04_prompt_and_interaction_spec.md`
  - `core/models.py`、`core/ports.py`、`tests/test_architecture_boundaries.py`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `core/followup.py`
  - `tests/test_followup.py`
- **禁止触碰边界**：
  - 严禁修改 `core/models.py`、`core/ports.py`、`core/config.py`、`core/buffer.py`、`core/identity.py`、`core/formatter.py`、`core/prompt_builder.py`、`core/__init__.py`、`main.py`、`_conf_schema.json`、`metadata.yaml`、`pyproject.toml`、`tests/test_architecture_boundaries.py`、`docs/*`、`tasks/*`。
  - 严禁触碰 `tests/test_config.py` 与 `tests/test_buffer.py`（与并行子任务 `T5.2` 保持严格文件零重叠）。

---

## 5. 核心交付物与实现要点

1. **`core/followup.py`**（仅依赖 Python 3.11+ 标准库、`core.models` 与 `core.ports`）：
   - **`FollowupTracker`（实现 `FollowupTrackerPort`，双层 LRU + 惰性 TTL 清理）**：
     - 构造支持双有界内存与确定性单调时钟注入：默认群级上限 `max_groups = 1024`、每群用户上限 `max_users_per_group = 512`（即 `1024×512` 双层 LRU）、陈旧状态过期阈值 `stale_ttl_seconds = 600.0`，并支持注入 `monotonic_clock`（默认 `time.monotonic`，确保离线单测无需 `sleep` 即可确定性推进时间）；
     - 内部采用嵌套 `OrderedDict[str, OrderedDict[str, FollowupState]]`：群与用户两层读写均刷新 LRU 活跃顺序，超限时通过 `popitem(last=False)` 淘汰最久未活跃条目，杜绝长期运行内存无限增长；
     - **惰性过期清理**：在读/写路径中自动清理距今超过 `stale_ttl_seconds`（默认 `600.0` 秒）的过期状态，并在某群内用户字典清空后回收对应空群键；
     - 完整实现 `FollowupTrackerPort` 全部方法（`mark_bot_replied` 刷新单调时间戳并重置追问轮次、状态读取、轮次消耗、单用户清理供 `/reset` & `/new` 调用、整群清理等，精确方法名与参数以 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 为准）；
     - 全部方法保持纯同步原子操作（无 `await`），多群、多用户状态严格隔离。
   - **`is_meaningless_text`（无意义短文本过滤）**：
     - 基于标准库（如 `unicodedata`）精准识别空白、纯标点符号（中英文标点与常见符号）及有效语义字符数不足 `min_chars` 的文本，精确语义边界与判定规则以 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 与 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md) 为准。
   - **`evaluate_followup_candidate`（功能 2 规则层判定纯函数）**：
     - 严格按 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 与 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md) 的判定顺序与原因码返回不可变 `FollowupDecision`，全面覆盖以下维度：
       1. 功能开关（`settings.followup_enable`）；
       2. 粘性窗口状态存在性与时间窗口超时判定（对比单调时钟与窗口上限）；
       3. 追问最大轮次耗尽判定；
       4. 适用范围判定（`followup_scope == "partner_only"` 仅伴侣放行 vs `"all"` 全员放行）；
       5. 提及与引用边界：`@机器人`（留给宿主正常管线防重触发）、`@所有人` 拦截、`@其他成员` 拦截、引用他人消息拦截（区分引用机器人/无引用/缺失 `sender_id` 的安全放行边界）；
       6. 排除前缀匹配：直接消费 `settings.followup_exclude_prefixes_lower` 执行大小写不敏感前缀拦截；
       7. **纯图片放行 vs 无文本纯表情/语音/文件拦截 vs 纯标点/短文本拦截（核心语义红线）**：
          - 纯图片追问（含图片且文本为空，在满足窗口/轮次/范围/非 @他人/非引用他人前提下）**明确放行**；
          - 无文本的纯表情/语音/文件等非图片媒体消息**明确拦截**；
          - 纯标点或有效字符不足的短文本（不符合纯图片放行条件时）经 `is_meaningless_text` **明确拦截**；
       8. 规则层全部通过后，根据意图门禁配置状态给出直接触发或进入意图门禁的 `FollowupDecision`。
   - **`build_intent_gate_prompt`（功能 3 意图门禁 Prompt 构造）**：
     - 严格按 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md) 的模板、指令约束与安全边界，将近期群聊记录（`Sequence[GroupRecord]`，由宿主经 `peek_recent` 只读提供）、当前发言人身份标签、当前消息内容与图片/引用状态组装为轻量二元判断 Prompt，保证空上下文与超长文本均安全处理。
   - **`parse_intent_gate_answer`（功能 3 意图门禁响应解析）**：
     - 严格按 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 与 [../../docs/04_prompt_and_interaction_spec.md](../../docs/04_prompt_and_interaction_spec.md) 解析快模型原始文本并返回不可变 `IntentGateDecision`：支持常见大小写、空白、标点及思维链标签剥离，明确识别肯定/否定结论；对 `None`、空串、模糊或不可解析响应采取**保守拒绝降级策略**（宁可漏答也不群聊抢话），绝不抛异常。
2. **`tests/test_followup.py`（纯离线全分支单元测试）**：
   - 全覆盖 `FollowupTracker` 双层 LRU（含缩小容量参数压测淘汰顺序）、`stale_ttl_seconds=600.0` 惰性过期清理与空群回收、注入单调时钟推进、`mark_bot_replied` 重置轮次、轮次消耗、单用户清理（不影响同群他人）与多群隔离；
   - 全覆盖 `is_meaningless_text` 各类中英文标点、纯空白、混合字符与 `min_chars` 临界值；
   - 全覆盖 `evaluate_followup_candidate` 全部决策分支（开关、无状态、窗口临界、轮次临界、`partner_only`/`all`、`@机器人`/`@所有人`/`@他人`、引用他人/引用机器人/无引用、大小写排除前缀、**纯图片放行**、**无文本纯表情/语音/文件拦截**、**纯标点/短文本拦截**、带图但命中排除前缀拦截、开启/关闭意图门禁分支）；
   - 全覆盖 `build_intent_gate_prompt` 渲染结构与 `parse_intent_gate_answer` 正常/变体/异常降级全分支。

---

## 6. 红线检查项

- **依赖方向红线**：`core/followup.py` **仅允许导入 Python 标准库、`core.models` 与 `core.ports`**；严禁导入 `astrbot.*`、任何第三方库或任何其他 `core.*` 模块（如 `core.config`、`core.buffer`、`core.identity`、`core.formatter`、`core.prompt_builder`）。
- **纯同步与零 IO 副作用**：`core/followup.py` 严禁包含 `await`、网络请求、文件 IO 或访问真实时钟以外的全局可变状态。
- **纯图片与无意义消息语义红线**：严禁误杀合法纯图片追问，也严禁放行纯标点或无文本纯表情/语音/文件消息。
- **保守降级红线**：意图门禁响应解析遇非法/模糊输出必须保守拒绝，绝不抛出未捕获异常。
- **强制脱敏**：严禁在源码、Prompt 模板或测试夹具中构造 32 位十六进制字符串、真实个人昵称/人设名、真实群号或硬编码宿主绝对路径；测试夹具统一使用语义化测试 ID（如 `"test_partner_uid_1"`、`"test_member_uid_1"`）与标准占位符（`<GROUP_ID_A>`、`<PARTNER_NICKNAME>`）。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_followup.py tests/test_models.py tests/test_architecture_boundaries.py -v
uv run ruff check core/followup.py tests/test_followup.py
uv run ruff format --check core/followup.py tests/test_followup.py
uv run pyright core/followup.py tests/test_followup.py
```

- **必须覆盖的核心测试场景清单**：
  1. `FollowupTracker` 双层 LRU（超群上限与超单群用户上限淘汰最久未活跃项）、`stale_ttl_seconds=600.0` 惰性过期清理与空群回收、注入单调时钟确定性验证、`mark_bot_replied` 重置轮次、`clear_user` 单用户隔离清理；
  2. `is_meaningless_text` 全边界：空串、纯空白、中英文标点、符号、短于 `min_chars` 与满足 `min_chars` 的中英文/数字文本；
  3. `evaluate_followup_candidate` 全规则矩阵：窗口内/外、轮次内/满、`partner_only` vs `all`、`@机器人`/`@所有人`/`@他人`、引用他人 vs 引用机器人、排除前缀大小写不敏感、**纯图片放行**、**无文本纯表情/语音/文件拦截**、**纯标点与短文本拦截**、意图门禁开关组合；
  4. `build_intent_gate_prompt`（空上下文、多条上下文截断与顺序、发言人身份与当前消息/媒体摘要）及 `parse_intent_gate_answer`（`YES`/`NO`、空白/大小写/标点/思维链包裹、`None`/空串/乱码保守拒绝）；
  5. `tests/test_architecture_boundaries.py` 确认 `core/followup.py` 依赖方向与全仓脱敏 0 违规。
- **通过标准**：上述 4 条命令退出码全为 `0`；`pytest` 0 Failed / 0 Error / 0 Skipped，`ruff` 与 `pyright` 均为 0 Error、0 Warning。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`core/followup.py`、`tests/test_followup.py`）与各核心类/函数实现要点摘要；
2. 4 条本地离线验收命令的完整执行结果与用例统计；
3. 红线检查项自检结论（仅依赖 stdlib + `core.models`/`core.ports`、双层 LRU + TTL 清理、纯图片放行与纯媒体/标点拦截精确、意图解析保守降级、脱敏通过、未触碰 `T5.2` 文件）；
4. 如发现 `core/models.py` 或 `core/ports.py` 冻结契约与设计文档存在差异，禁止私自修改上游契约并立即上报主会话。
