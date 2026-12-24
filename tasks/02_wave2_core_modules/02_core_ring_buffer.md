# 子任务书 `T2.2`：全群共享环形缓冲与按 UMO 增量游标（`core/buffer.py`）

## 1. 任务元信息

- **任务 ID**：`T2.2`
- **所属波次**：Wave 2（[./README.md](./README.md) | 总索引：[../README.md](../README.md)）
- **执行方式**：可并行（与 `T2.1`、`T2.3`、`T2.4` 文件范围完全互斥；多写并行时须采用工作区隔离）
- **建议子代理角色**：`RingBuffer Core Implementer`
- **权威契约与规范引用**：
  - [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)（`GroupBufferPort` 协议、`GroupRingBuffer` 方法签名、并发与容量热调语义）
  - [../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)（`GroupRecord` 字段、`group_key` 规范与容量配额语义）
  - [../../docs/01_architecture_and_boundaries.md](../../docs/01_architecture_and_boundaries.md)（多群隔离、纯内存无持久化与单线程 `asyncio` 原子安全要求）
  - [../../AGENTS.md](../../AGENTS.md)

---

## 2. 任务目标与范围

- **任务目标**：实现 `core/buffer.py` 中的 `GroupRingBuffer`（满足 `core/ports.py` 的 `GroupBufferPort` 协议），提供按 `platform_id:group_id` 严格隔离的定长环形缓冲区、群内单调递增 `seq`、按 `(group_key, umo)` 独立维护的增量读取游标、`/reset` 恢复回补、防自复读的机器人回复游标推进及配置热调容量适配，并配套 `tests/test_buffer.py`。
- **不在范围内**：不做磁盘/SQLite 持久化；不读写私聊会话；不直接解析 AstrBot 事件或消息组件。

---

## 3. 前置依赖

- **阻塞前置**：Wave 1 退出门禁（`T1.1`、`T1.2`）100% 通过。
- **最小上下文读取清单**：本任务书、[../../docs/02_data_and_config_contracts.md](../../docs/02_data_and_config_contracts.md)、[../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)、`core/models.py`、`core/ports.py`。

---

## 4. 允许读写的文件范围与禁止触碰边界

- **允许读取**：
  - `tasks/02_wave2_core_modules/02_core_ring_buffer.md`
  - `docs/01_architecture_and_boundaries.md`
  - `docs/02_data_and_config_contracts.md`
  - `docs/03_interface_and_hook_contracts.md`
  - `core/models.py`、`core/ports.py`、`pyproject.toml`、`AGENTS.md`
- **允许创建/修改（严格仅限）**：
  - `core/buffer.py`
  - `tests/test_buffer.py`
- **禁止触碰边界**：
  - 严禁修改 `core/models.py`、`core/ports.py`、`core/config.py`、其他 Wave 2 模块（`identity.py` / `formatter.py` / `prompt_builder.py`）、`main.py`、`tests/test_architecture_boundaries.py`、`docs/*`、`tasks/*`。

---

## 5. 核心交付物与实现要点

1. **`core/buffer.py`**（实现 `GroupBufferPort`）：
   - **构造签名与双有界内存防泄漏**（严格对齐 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md)）：
     - `GroupRingBuffer(max_size: int = 80, clock: Callable[[], str] | None = None, *, max_cursors_per_group: int = 512, max_groups: int = 1024)`；
     - 内部按 `group_key`（格式 `<PLATFORM_ID>:<GROUP_ID>`）使用群级 LRU `OrderedDict[str, deque[GroupRecord]]`（上限 `max_groups`，超限时淘汰最久未活跃群并同步清理该群序号与游标），严禁不同 `group_key` 之间共享缓冲、序号或游标；
     - 游标表采用**嵌套每群 LRU `dict[str, OrderedDict[str, int]]`**（每群上限 `max_cursors_per_group`）：读写或推进游标时调用 `move_to_end(umo)`，超限时 `popitem(last=False)` 淘汰该群最久未活跃 `umo` 游标，彻底防止长期运行高基数群成员导致内存无限增长。
   - **默认时钟 1 秒缓存**：
     - 当未注入自定义 `clock` 且调用方未传 `timestamp` 时，默认时间戳实现缓存同一整数秒（如 `int(time.time())`）对应的 `HH:MM:SS` 字符串，避免高频群聊中重复调用 `datetime.now().strftime("%H:%M:%S")`；显式注入 `clock` 或单次传入 `timestamp` 时始终按调用值精确生效，确保单测完全确定。
   - **群内单调递增 `seq`**：
     - 每群独立维护单调递增整数序号（从 `1` 开始）；即使旧记录因 `deque` 达到 `maxlen` 被自然淘汰，`seq` 也只增不减，绝不复用。
   - **非破坏性读取、O(1) 空增量早退与 `reversed(dq)` 逆序早停（`fetch_delta`）**：
     - 只读切片，**绝不 `popleft()` 消耗共享队列**；
     - **O(1) 空增量早退**：在常规增量分支（`not is_fresh_session` 且 `last_seq is not None`）下，若 `dq[-1].seq <= last_seq`（缓冲尾部最新记录仍不大于该 `umo` 游标），O(1) 立即推进游标（若 `exclude_seq` 更大）并返回 `[]`，零线性扫描；
     - **`reversed(dq)` 逆序早停**：无论是首次/重置回补分支（上限 `initial_inject`）还是常规增量分支（上限 `max_inject`），均从 `reversed(dq)` 尾部向前扫描，排除 `exclude_seq`，在常规分支遇到 `r.seq <= last_seq` 或收集满目标条数时立即 `break`，最后反转收集列表返回严格按 `seq` 升序排列的 `list[GroupRecord]`；
     - 游标推进：严格按 [../../docs/03_interface_and_hook_contracts.md](../../docs/03_interface_and_hook_contracts.md) 计算 `new_cursor = max(last_seq or 0, delta[-1].seq if delta else 0, exclude_seq or 0)`，若 `new_cursor > 0` 则更新该群 LRU 游标并刷新活跃顺序（空缓冲但 `exclude_seq is not None` 时亦更新为 `max(prev_cursor, exclude_seq)`）；当无新增记录时返回空列表 `[]` 且不丢游标。
   - **显式游标重置（`reset_cursor`）**：
     - 从对应群的 `OrderedDict` 中清除指定 `umo` 的已读游标，使该用户下一次触发 LLM 时自动回补最近 `initial_inject_messages` 条全群背景，而不影响同群其他用户的游标。
   - **机器人回复写入与防自复读推进（`append_bot_reply`）**：
     - 将机器人自身群回复以 `is_bot=True`、`reply_to_tag` 写入目标 `group_key` 缓冲并分配新 `seq`；
     - **关键游标规则**：仅推进被回复目标 `umo` 自己的游标至 `max(prev_cursor, new_seq)` 并刷新 LRU 活跃顺序，**绝不推进同群其他成员的游标**，确保其他成员下轮可见机器人对他人的回复。
   - **配置热调容量适配（`resize`）**：
     - 当 `new_max_size` 未变化时 O(1) 空操作；发生变化（扩容或缩容）时平滑重建已有群的 `deque(existing_records, maxlen=new_max_size)`，自动保留最新记录且保持 `seq` 与全部游标完好无损。
   - **纯同步原子操作**：全部读写方法均为纯同步方法（无 `await`），在单线程 `asyncio` 事件循环下天然具备原子并发安全性。
2. **`tests/test_buffer.py`**：
   - 覆盖多群隔离、单调 `seq`、满容量淘汰、多用户并发防复读、`/reset` 与 `is_fresh_session` 恢复回补、`exclude_seq`、O(1) 空增量早退、`reversed(dq)` 逆序早停、每群 LRU 游标上限与群数上限淘汰、时钟注入与 1 秒默认缓存及容量热扩缩容等全部核心逻辑。

---

## 6. 红线检查项

- **依赖方向红线**：`core/buffer.py` 仅允许导入 Python 标准库、`core.models` 与 `core.ports`；严禁导入 `astrbot.*` 或其他 Wave 2 模块。
- **多群零串流与零私聊**：不提供跨群合并查询接口，不同 `group_key` 数据完全隔离。
- **非破坏性保证**：任何读取操作不得删除或修改缓冲内已有 `GroupRecord`。
- **同步原子与零副作用**：无异步 `await`、无磁盘 IO、无网络调用，异常参数（如空 `group_key`、非法容量）按契约安全兜底。
- **强制脱敏**：测试夹具严禁构造 32 位十六进制字符串，统一使用标准群占位符 `<GROUP_ID_A>` / `<GROUP_ID_B>`、`<PARTNER_NICKNAME>` 与语义化测试 ID（如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`）。

---

## 7. 本地离线验收命令与通过标准

```bash
uv run pytest tests/test_buffer.py tests/test_architecture_boundaries.py -v
uv run ruff check core/buffer.py tests/test_buffer.py
uv run ruff format --check core/buffer.py tests/test_buffer.py
uv run pyright core/buffer.py tests/test_buffer.py
```

- **必须覆盖的核心测试场景清单**：
  1. 多群严格隔离：向群 A 与群 B 分别写入消息，验证群 A `fetch_delta` 不含任何群 B 记录，且两群 `seq` 各自从 `1` 独立递增；
  2. 多用户并发与防自复读闭环：用户 A 发言（`seq=1`）→ 机器人回复 A（`append_bot_reply`, `seq=2`，仅推进 A 游标至 `2`）→ 用户 B 发言（`seq=3`）并 `fetch_delta(exclude_seq=3)` 验证 B 看到 `seq=1, 2` → A 再次发言（`seq=4`）并 `fetch_delta(exclude_seq=4)` 验证 A **只看到 `seq=3`**（绝不复读 `seq=1, 2`）；
  3. `exclude_seq` 精确排除：当前触发消息不会出现在本次返回的 `delta` 中，且游标能正确推进过该 `seq`；
  4. `is_fresh_session=True` 与 `reset_cursor` 恢复：已读到最新游标的用户 A 在 `reset_cursor` 或 `is_fresh_session=True` 后，能回补最近 `initial_inject_messages` 条记录（同时排除 `exclude_seq`），且不影响用户 B 游标；
  5. 环形淘汰与单调 `seq`：写入超出 `buffer_max_size` 的记录后，仅保留最新 `buffer_max_size` 条且 `seq` 持续单调递增；
  6. O(1) 空增量早退与逆序早停截断：当 `dq[-1].seq <= last_seq` 时快速返回 `[]` 且不丢游标；未读记录数超过 `max_inject_messages` 时通过 `reversed(dq)` 早停仅返回最新 `max_inject_messages` 条且保持 `seq` 升序；
  7. LRU 有界内存淘汰：设置小上限（如 `max_cursors_per_group=3`、`max_groups=2`），验证超过 `max_cursors_per_group` 时最久未活跃 `umo` 游标被淘汰（再次读取触发首次回补）且近期活跃 `umo` 保留；超过 `max_groups` 时最久未活跃群被淘汰释放内存；
  8. 配置热调容量与默认时钟：运行期将 `buffer_max_size` 调小（如 `20 -> 5`）自动截留最新 5 条，调大（如 `5 -> 30`）后续可正常容纳至 30 条，期间 `seq` 与游标不丢失；验证注入 `clock`/`timestamp` 精准生效且默认时钟产出合法 `HH:MM:SS`。
- **通过标准**：上述 4 条命令全部退出码 `0`；`pytest` 100% 通过（0 Failed / 0 Error / 0 Skipped），`ruff` 与 `pyright` 均为 0 Error。

---

## 8. 子代理回报要求

按 [../../AGENTS.md](../../AGENTS.md) 第 4 节回报主会话，内容须包含：

1. 实际创建的文件清单（`core/buffer.py`、`tests/test_buffer.py`）与缓冲/游标算法要点摘要；
2. 4 条离线验收命令的完整结果与用例统计；
3. 红线检查项自检结论（多群隔离、防自复读、非破坏性、同步无 `await`、零 `astrbot` 依赖）；
4. 如遇到与 `core/ports.py` 接口签名冲突，禁止修改 `ports.py` 并立即上报主会话。
