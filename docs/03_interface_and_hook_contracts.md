# 03 模块接口与 AstrBot 钩子契约

> **文档归属**：权威设计事实源（SSOT）  
> **插件版本**：`v0.2.0`  
> **契约版本**：`v1.2`（向后兼容 `v1.1` / `v1.0`，对应 `core/models.py` 的 `CONTRACT_VERSION = "1.2"`）  
> **适用宿主**：AstrBot v4.30.5

本文定义 `core/` 跨层端口协议、全部核心模块（含 `v1.2` 新增 `core/followup.py`）的公开接口签名、AstrBot v4.30.5 三大生命周期钩子的执行时序（含 Hook 1 异步生成器免唤醒续聊与 Hook 3 粘性窗口刷新）、事件扩展状态（`event.extra`）流转规则、`/reset` 与 `/new` 双保险恢复机制，以及各类边界场景与配置热更新的行为契约。

---

## 1. 跨层端口与鸭子类型协议（`core/ports.py`）

`core/ports.py` 位于 Layer 1，仅依赖 Python 3.11+ 标准库与 `core/models.py`，定义以下 `typing.Protocol` 以解耦各层并确保 `core/` 零 `astrbot` 导入：

### 1.1 `IdentityLookupPort`
供 Layer 3（`core/formatter.py`）在渲染 `@` 组件时查询目标用户的身份标签，禁止 `formatter.py` 直接导入 `core/identity.py` 具体实现类：

```python
from typing import Protocol
from core.models import SenderIdentity

class IdentityLookupPort(Protocol):
    def resolve(self, user_id: str, nickname: str = "") -> SenderIdentity:
        """按平台真实 user_id 精确判定发送者身份（绝不按昵称授权）。"""
        ...

    def lookup_display_tag(self, user_id: str, fallback_name: str = "") -> str:
        """查询目标用户的规范展示标签（用于 @ 提及增强与群记录标注）。"""
        ...
```

### 1.2 `GroupBufferPort`
供 Layer 4（`main.py`）消费的共享环形缓冲端口，并为未来持久化替换预留稳定契约：

```python
from typing import Protocol
from core.models import GroupRecord

class GroupBufferPort(Protocol):
    def append_user_message(
        self,
        group_key: str,
        sender_id: str,
        sender_tag: str,
        content: str,
        umo: str,
        timestamp: str | None = None,
    ) -> int:
        """追加一条群成员公开发言，返回群内单调递增序号 seq。"""
        ...

    def append_bot_reply(
        self,
        group_key: str,
        umo: str,
        bot_name: str,
        reply_to_tag: str,
        content: str,
        timestamp: str | None = None,
    ) -> int:
        """追加机器人群回复并原子推进被回复目标 umo 的游标（不推进其他成员游标），返回 seq。"""
        ...

    def fetch_delta(
        self,
        group_key: str,
        umo: str,
        *,
        exclude_seq: int | None = None,
        is_fresh_session: bool = False,
        max_inject: int = 25,
        initial_inject: int = 15,
    ) -> list[GroupRecord]:
        """按 umo 游标读取增量群记录并推进该 umo 游标，返回按 seq 升序排列的只读记录列表。"""
        ...

    def reset_cursor(self, group_key: str, umo: str) -> None:
        """清除指定 (group_key, umo) 的已读游标，使下一轮触发首次回补。"""
        ...

    def resize(self, new_max_size: int) -> None:
        """热调整单群环形缓冲容量（缩容保留最新记录，扩容保留全部现有记录）。"""
        ...

    def peek_recent(self, group_key: str, limit: int = 5) -> list[GroupRecord]:
        """（v1.2 新增）只读切片获取指定群最近最多 limit 条记录（按 seq 升序）。严禁新建群桶，严禁读取或修改任何游标（_cursors）。"""
        ...
```

### 1.3 `FollowupTrackerPort`（`v1.2` 新增）
供 Layer 2（`evaluate_followup_candidate`）与 Layer 4（`main.py`）面向协议解耦消费的连续对话粘性窗口端口，为未来持久化或自定义窗口策略预留稳定契约：

```python
from typing import Protocol
from core.models import FollowupState

class FollowupTrackerPort(Protocol):
    def get_state(self, group_key: str, sender_id: str) -> FollowupState | None:
        """查询指定群内指定用户的有效粘性窗口状态（若已过 stale TTL 则惰性清理并返回 None）。"""
        ...

    def mark_bot_replied(
        self,
        group_key: str,
        sender_id: str,
        *,
        is_followup: bool,
    ) -> FollowupState:
        """记录机器人刚回复该用户并刷新单调时间戳：is_followup=False 重置 consecutive_turns=0；is_followup=True 则自增 consecutive_turns。"""
        ...

    def clear_user(self, group_key: str, sender_id: str) -> None:
        """清理指定群内指定用户的粘性窗口状态（例如 /reset 或 /new 触发时同步调用）。"""
        ...

    def clear_group(self, group_key: str) -> None:
        """清理指定群的全部粘性窗口状态。"""
        ...

    def now(self) -> float:
        """返回当前单调时钟秒数（默认 time.monotonic()，供单测注入确定性虚拟时钟）。"""
        ...
```

- **严禁 `@runtime_checkable`**：`FollowupTrackerPort` 仅作静态类型与依赖解耦协议，严禁加注 `@runtime_checkable` 或在热路径执行 `isinstance(..., FollowupTrackerPort)`。

### 1.4 宿主无关静态类型协议与零反射读取规范（`v1.1` 升级）
为使 Layer 3 在零 `astrbot` 导入前提下通过 `pyright` 严格类型检查，`core/ports.py` 声明**仅用于静态类型标注**的轻量协议：

```python
from typing import Protocol

class TextPartLike(Protocol):
    @property
    def text(self) -> str: ...
```

- **禁止运行态 `@runtime_checkable` 检查**：`TextPartLike`、`IdentityLookupPort`、`GroupBufferPort` 与 `FollowupTrackerPort` 全部**严禁**加注 `@runtime_checkable`，且**严禁**在运行态热路径执行运行时协议 `isinstance` 检查（Python 运行时协议反射存在显著开销）。
- `core/prompt_builder.py` 读取 `existing_parts: Sequence[object]` 时，一律采用 `text = getattr(part, "text", None)` 配合 `isinstance(text, str)` 的零反射快路径，严禁依赖 `astrbot.core.agent.message.TextPart` 运行时类。
- `core/formatter.py` 读取消息组件链 `components: Sequence[object]` 时，仅通过 `type(comp).__name__` 与 `getattr` 安全提取属性（详见 [`04_prompt_and_interaction_spec.md`](./04_prompt_and_interaction_spec.md)），严禁导入 `astrbot.api.message_components`。

---

## 2. 核心模块公开接口签名

### 2.1 配置解析、指纹缓存与群过滤（`core/config.py`）

```python
from collections.abc import Mapping
from typing import Any
from core.models import PluginSettings

def parse_plugin_settings(raw_config: Mapping[str, Any] | None) -> PluginSettings:
    """将宿主配置字典解析为不可变 PluginSettings，完成类型校验、范围级联裁剪与脏值降级。"""
    ...

def compute_config_fingerprint(raw: Mapping[str, Any] | None) -> tuple[Any, ...]:
    """按 27 项冻结键提取不可变值级指纹（递归冻结 list/set/Mapping），用于检测 WebUI 热修改（含原地修改 list）。"""
    ...

class ConfigSnapshotCache:
    """原始配置指纹快照缓存：未变更时 O(1) 返回缓存，变更时重新解析。"""

    def get_or_parse(
        self,
        raw: Mapping[str, Any] | None,
    ) -> tuple[PluginSettings, bool]:
        """返回 (settings, changed)：首次调用或指纹变化时 changed=True，命中缓存时 changed=False。"""
        ...

def is_group_enabled(settings: PluginSettings, platform_id: str, group_id: str) -> bool:
    """判定指定群是否生效（disabled 或白/黑名单均空时 O(1) 早退跳过 make_group_key；非空时 O(1) 查 frozenset）。"""
    ...
```

**`ConfigSnapshotCache` 契约要点**：
- `compute_config_fingerprint` 必须以值级冻结方式覆盖全部 **27 项**冻结键（含 10 项 `followup_*` 配置；对 `list`/`set` 转不可变 `tuple`、对 `Mapping` 按有序键值转 `tuple`），确保即使宿主 WebUI 在原地执行 `config["partner_ids"].append(...)` 或修改 `config["followup_exclude_prefixes"]` 也能立即产生新指纹并使缓存失效；
- 当指纹与上次缓存一致时，`get_or_parse` 跳过全部校验、裁剪与 `json.loads`，以 O(1) 直接返回 `(cached_settings, False)`。

> 注：`make_group_key(platform_id: str, group_id: str) -> str` 定义于 `core/models.py`（Layer 1），供 `core/config.py` 与 `main.py` 复用。

### 2.2 发送者身份解析器（`core/identity.py`）

```python
from core.models import PluginSettings, SenderIdentity

class IdentityResolver:
    """实现 IdentityLookupPort；严格基于真实 user_id 与 O(1) frozenset 判定身份。"""

    def __init__(self, settings: PluginSettings) -> None: ...

    def resolve(self, user_id: str, nickname: str = "") -> SenderIdentity: ...

    def lookup_display_tag(self, user_id: str, fallback_name: str = "") -> str: ...
```

**判定优先级不变量**：
1. 去除 `user_id` 首尾空白；若 `user_id` 为空，直接返回 `role="member"`。
2. 若 `user_id in settings.partner_id_set`（O(1) `frozenset` 查找）→ `role="partner"`（若同时存在于 `user_profiles`，可保留其 `alias`/`note` 供参考，但 `role` 恒为 `"partner"` 且 `display_tag` 恒为 `f"{base}(伴侣)"`）。
3. 否则若 `user_id in settings.user_profiles` → `role="known"`，带入 `profile.alias` 与 `profile.note`。
4. 否则 → `role="member"`。
5. **绝对禁止**根据 `nickname` 判断是否为 `"partner"` 或 `"known"`（防群内改名冒充）。

### 2.3 全群共享环形缓冲（`core/buffer.py`）

```python
from collections.abc import Callable
from core.models import GroupRecord

class GroupRingBuffer:
    """实现 GroupBufferPort；纯内存同步原子操作，零 I/O，内置双层 LRU 有界内存与 O(1)/O(k) 增量读取。"""

    def __init__(
        self,
        max_size: int = 80,
        *,
        clock: Callable[[], str] | None = None,
        max_cursors_per_group: int = 512,
        max_groups: int = 1024,
    ) -> None: ...

    @property
    def max_size(self) -> int: ...

    def append_user_message(
        self,
        group_key: str,
        sender_id: str,
        sender_tag: str,
        content: str,
        umo: str,
        timestamp: str | None = None,
    ) -> int: ...

    def append_bot_reply(
        self,
        group_key: str,
        umo: str,
        bot_name: str,
        reply_to_tag: str,
        content: str,
        timestamp: str | None = None,
    ) -> int: ...

    def fetch_delta(
        self,
        group_key: str,
        umo: str,
        *,
        exclude_seq: int | None = None,
        is_fresh_session: bool = False,
        max_inject: int = 25,
        initial_inject: int = 15,
    ) -> list[GroupRecord]: ...

    def reset_cursor(self, group_key: str, umo: str) -> None: ...

    def resize(self, new_max_size: int) -> None: ...

    def peek_recent(self, group_key: str, limit: int = 5) -> list[GroupRecord]: ...
```

**核心算法与有界内存契约（`v1.1` / `v1.2`）**：
- **1 秒粒度默认时钟缓存**：
  - 当构造时未注入自定义时钟（`clock is None`）且调用方未显式传入 `timestamp` 时，按整秒时间戳缓存当秒的 `"HH:MM:SS"` 格式化结果，消除同秒高频写入下的重复 `strftime` 开销；
  - 当构造时注入了 `clock` 回调或调用时显式传入了 `timestamp` 时，**严禁走缓存**，保证离线单测完全确定。
- **双层有界 LRU 游标与群表淘汰（修正 `v1.0` 无界游标条款，防止长期运行内存泄漏）**：
  - 群存储采用 `OrderedDict[str, deque[GroupRecord]]`；每群游标采用嵌套 `dict[str, OrderedDict[str, int]]`（即 `_group_cursors[group_key][umo] = seq`）；
  - **单群 UMO 游标上限（`max_cursors_per_group`，默认 `512`）**：每次读取或更新某 `umo` 游标时调用 `move_to_end(umo)`；若该群游标数超过 `max_cursors_per_group`，循环 `popitem(last=False)` 淘汰最久不活跃的 `umo` 游标（被淘汰成员日后再次发言时自动视作无游标并安全回补最近 `initial_inject` 条群背景）；
  - **全局群上限（`max_groups`，默认 `1024`）**：每次读写某 `group_key` 时调用 `move_to_end(group_key)`；若群数量超过 `max_groups`，循环 `popitem(last=False)` 淘汰最久未活跃群，并同步清理该群对应的 `_seq_counter` 与 `_group_cursors` 子表。
- **`append_user_message`**：触活群 LRU，递增 `_seq_counter[group_key]`（从 1 开始），追加 `GroupRecord(is_bot=False, reply_to_tag="", ...)`（自动预渲染 `rendered_line`）至定长 `deque`；**不推进**任何 `umo` 游标。
- **`append_bot_reply`**：触活群 LRU，递增 `_seq_counter[group_key]`，追加 `GroupRecord(is_bot=True, sender_id="__bot__", sender_tag=bot_name, reply_to_tag=reply_to_tag, ...)`，并**仅原子推进**被回复目标 `umo` 的 LRU 游标至 `max(prev_cursor, new_seq)`。严禁推进同群其他成员游标，确保：
  - 被回复用户下次发言时不会在“群背景”里重复看到机器人刚对自己的回复；
  - 群内其他成员下次发言时能看见机器人刚对前一位成员说了什么。
- **`fetch_delta`（O(1) 空增量早退 + `reversed(dq)` 双条件逆序早停）**：
  1. 若 `group_key` 无缓冲或 `dq` 为空：若 `exclude_seq is not None`，将目标 `umo` 游标更新为 `max(prev_cursor, exclude_seq)`；返回 `[]`。
  2. 触活群 LRU，读取该群游标子表中的 `last_seq`（若存在则 `move_to_end(umo)`）。
  3. **O(1) 空增量早退**：在分支 B（`not is_fresh_session` 且 `last_seq is not None`）下，若 `dq[-1].seq <= last_seq`（队尾最新记录序号不大于已读游标），直接按需推进游标至 `max(last_seq, exclude_seq or 0)` 并 **O(1) 立即返回 `[]`**，零队列遍历。
  4. **`reversed(dq)` 双条件逆序早停（O(k)）**：
     - **分支 A（新会话或已重置：`is_fresh_session is True` 或 `last_seq is None`）**：设 `limit = max(1, initial_inject)`，遍历 `for r in reversed(dq):`，跳过 `r.seq == exclude_seq`，收集至 `len(collected) >= limit` 立即 `break`；
     - **分支 B（常规增量读取：`not is_fresh_session` 且 `last_seq is not None`）**：设 `limit = max(1, max_inject)`，遍历 `for r in reversed(dq):`，一旦遇到 **`r.seq <= last_seq`** 或收集满 **`len(collected) >= limit`** 立即 `break`（期间跳过 `r.seq == exclude_seq`）；
     - 对收集结果执行 `collected.reverse()` 恢复严格 `seq` 升序。
  5. **游标推进**：计算 `new_cursor = max(last_seq or 0, collected[-1].seq if collected else 0, exclude_seq or 0)`；若 `new_cursor > 0`，写入 `_group_cursors[group_key][umo] = new_cursor` 并执行单群 LRU 上限维护。
  6. 返回按 `seq` 严格升序排列的 `list[GroupRecord]`（无他人新消息时返回 `[]`，上游跳过群背景注入实现零冗余 Token）。
- **`peek_recent`（`v1.2` 新增，纯只读切片）**：
  1. 若 `limit <= 0` 或 `group_key` 不在当前缓冲字典中，直接返回 `[]`——**严禁为不存在的 `group_key` 创建空群桶**；
  2. 若队列为空，返回 `[]`；否则仅截取尾部最多 `limit` 条记录并按 `seq` 严格升序返回独立新 `list[GroupRecord]` 副本（供功能 3 意图门禁在 `await` 前完成无锁只读快照）；
  3. **严禁读取、创建或修改 `_group_cursors`（`_cursors`）与 `_seq_counter`**，保证意图门禁预览绝不干扰任何成员的正常增量游标。

### 2.4 消息归一化器（`core/formatter.py`）

```python
from collections.abc import Sequence
from core.models import NormalizedMessage, PluginSettings
from core.ports import IdentityLookupPort

class MessageFormatter:
    """宿主无关的消息组件链归一化、过滤与截断器。"""

    def detect_reset_command(
        self,
        components: Sequence[object],
        raw_text_fallback: str = "",
    ) -> bool:
        """判定消息是否为 /reset 或 /new 会话重置指令（不区分大小写）。"""
        ...

    def format_components(
        self,
        components: Sequence[object],
        *,
        settings: PluginSettings,
        identity_lookup: IdentityLookupPort | None = None,
        bot_self_id: str = "",
        raw_text_fallback: str = "",
    ) -> NormalizedMessage:
        """将消息组件链清洗、归一化、过滤与截断为 NormalizedMessage。"""
        ...
```

### 2.5 提示词拼装与冲突去重器（`core/prompt_builder.py`）

```python
from collections.abc import Sequence
from core.models import GroupRecord, PluginSettings, PromptBlocks, SenderIdentity

class PromptBuilder:
    """宿主无关的 <system_reminder> 拼装与内置上下文索引定位器。"""

    def build_identity_block(
        self,
        identity: SenderIdentity,
        settings: PluginSettings,
    ) -> str | None: ...

    def build_group_context_block(
        self,
        records: Sequence[GroupRecord],
        settings: PluginSettings,
    ) -> str | None: ...

    def find_builtin_group_context_indices(
        self,
        existing_parts: Sequence[object],
    ) -> tuple[int, ...]: ...

    def build(
        self,
        *,
        identity: SenderIdentity | None = None,
        records: Sequence[GroupRecord],
        settings: PluginSettings,
        is_group: bool,
        existing_parts: Sequence[object] = (),
    ) -> PromptBlocks: ...
```

> **零分配身份省略约定（`v1.1`）**：当关闭 `inject_identity_reminder`（或私聊关闭 `inject_identity_in_private`）时，调用方可免构造 `SenderIdentity` 直接传入 `identity=None`；当需生成身份块但 `identity is None` 时安全产出 `identity_block=None`。

### 2.6 连续对话粘性窗口与轻量意图门禁（`core/followup.py`，`v1.2` 新增）

`core/followup.py` 位于 Layer 2，**仅允许导入 Python 3.11+ 标准库、`core/models.py` 与 `core/ports.py`**（严禁导入 `astrbot` 及同层/上层具体实现模块），公开以下核心类与纯函数：

```python
from collections.abc import Callable, Sequence
from core.models import (
    FollowupCandidateInput,
    FollowupDecision,
    FollowupState,
    GroupRecord,
    IntentGateDecision,
    PluginSettings,
)
from core.ports import FollowupTrackerPort

class FollowupTracker:
    """实现 FollowupTrackerPort；双层有界 LRU + 单调时钟 + 读/写惰性过期清理，零后台协程。"""

    def __init__(
        self,
        *,
        clock: Callable[[], float] | None = None,
        max_groups: int = 1024,
        max_users_per_group: int = 512,
        stale_ttl_seconds: float = 600.0,
    ) -> None: ...

    def get_state(self, group_key: str, sender_id: str) -> FollowupState | None: ...

    def mark_bot_replied(
        self,
        group_key: str,
        sender_id: str,
        *,
        is_followup: bool,
    ) -> FollowupState: ...

    def clear_user(self, group_key: str, sender_id: str) -> None: ...

    def clear_group(self, group_key: str) -> None: ...

    def now(self) -> float: ...

def is_meaningless_text(text: str) -> bool:
    """判定纯文本是否为空白或仅由标点/符号组成（不含任何有效字母、数字或汉字字符）。"""
    ...

def evaluate_followup_candidate(
    candidate: FollowupCandidateInput,
    settings: PluginSettings,
    tracker: FollowupTrackerPort,
) -> FollowupDecision:
    """执行功能 2 纯内存零成本硬规则漏斗判定，按冻结短路顺序返回 FollowupDecision。"""
    ...

def build_intent_gate_prompt(
    recent_records: Sequence[GroupRecord],
    *,
    current_sender_tag: str,
    current_message_text: str,
    bot_display_name: str,
    exclude_seq: int | None = None,
) -> str:
    """构造约 200 Token 极简意图门禁提示词（直接复用 GroupRecord.rendered_line 并跳过 exclude_seq）。"""
    ...

def parse_intent_gate_answer(raw_text: str | None) -> IntentGateDecision:
    """容错解析轻量小模型输出为 IntentGateDecision（仅明确 YES/NO 合法，其余返回 intent_unparseable）。"""
    ...
```

#### 2.6.1 `FollowupTracker` 有界内存与单调时钟契约
- **单调时钟**：默认使用 `time.monotonic`（免疫系统 NTP 校时与时区调整），构造支持注入确定性 `clock` 回调供离线单测验证。
- **双层有界 LRU**：采用与 `GroupRingBuffer` 同构的 `OrderedDict[str, OrderedDict[str, FollowupState]]`，受 `max_groups=1024` 与 `max_users_per_group=512` 双重上限约束；每次读写触活 `move_to_end`，超限时按 LRU 顺序 `popitem(last=False)` 确定性淘汰最久未活跃群或用户。
- **读/写惰性过期清理（零后台协程）**：默认 `stale_ttl_seconds=600.0`。在 `get_state` 与 `mark_bot_replied` 时顺带检测并清理 `now - state.last_bot_reply_ts > stale_ttl_seconds` 的过期记录（当某群子表变空时同步移除群键）；严禁创建后台清理协程或定时任务。
- **连续轮次更新语义**：
  - `mark_bot_replied(group_key, sender_id, is_followup=False)`：说明本轮是正常显式唤醒（`@` / 唤醒词），写入 `FollowupState(last_bot_reply_ts=now, consecutive_turns=0)`；
  - `mark_bot_replied(group_key, sender_id, is_followup=True)`：说明本轮由免唤醒续聊触发，若存在未过 stale TTL 的原状态则写入 `consecutive_turns = prev.consecutive_turns + 1`（否则写 `1`），并刷新 `last_bot_reply_ts=now`。

#### 2.6.2 功能 2 硬规则漏斗冻结短路顺序（`evaluate_followup_candidate`）
判定必须严格按以下顺序短路求值（命中即刻返回 `allowed=False, needs_intent_gate=False`）：

| 顺序 | 判定条件 | 短路 `reason` | 关键语义说明 |
|---|---|---|---|
| 1 | `not settings.followup_enable` | `"disabled"` | 总开关关闭，零后续开销 |
| 2 | `candidate.is_at_or_wake` | `"already_woken"` | 已由宿主正常唤醒，严禁重复触发主 LLM（防双回复） |
| 3 | `candidate.is_command` | `"command"` | 斜杠命令或已被宿主解析为命令，不触发续聊 |
| 4 | `settings.followup_scope == "partner_only" and candidate.sender_role != "partner"` | `"scope_excluded"` | 仅伴侣模式下过滤非伴侣成员 |
| 5a | `tracker.get_state(group_key, sender_id) is None` | `"no_active_window"` | 该用户近期无机器人回复粘性窗口 |
| 5b | `elapsed > settings.followup_window_seconds`（其中 `elapsed = max(0.0, tracker.now() - state.last_bot_reply_ts)`） | `"window_expired"` | 已超出 `followup_window_seconds` 粘性时间窗 |
| 5c | `state.consecutive_turns >= settings.followup_max_turns` | `"max_turns_reached"` | 已达最大连续免唤醒轮次上限（附带当前 `remaining_seconds` 与 `consecutive_turns`） |
| 6 | `candidate.mentions_all` | `"mentions_all"` | `@全体成员` 属于全群通知而非单人追问 |
| 7 | `candidate.mentions_other` | `"mentions_other"` | 明确 `@` 其他群友，判定为与他人的对话 |
| 8 | `candidate.reply_to_other` | `"reply_to_other"` | 引用回复其他已知群友消息，判定为与他人的对话 |
| 9 | `settings.followup_exclude_prefixes_lower` 非空且 `candidate.plain_text.lstrip().lower()` 命中任意排除前缀 | `"excluded_prefix"` | 命中用户自定义排除前缀（不区分大小写） |
| 10 | `not candidate.has_image and is_meaningless_text(candidate.plain_text)` | `"empty_or_punctuation"` | **纯图片（`has_image=True`）允许放行**；纯空白、纯标点符号、以及不含图片且无有效文本的纯表情/纯语音/纯文件消息拦截 |
| 11 | 全部通过 | `"passed"` | 返回 `allowed=True, needs_intent_gate=settings.followup_intent_gate_enable, remaining_seconds=..., consecutive_turns=state.consecutive_turns` |

#### 2.6.3 Layer 4 候选信号抽取规范（`main.py` → `FollowupCandidateInput`）
`main.py` 从 AstrBot 宿主 `event` 抽取信号构造 `FollowupCandidateInput` 时，必须严格遵守以下兼容性规范：
- **`mentions_all`**：同时兼容 `type(comp).__name__ == "AtAll"` 与 OneBot 适配器常见的 `type(comp).__name__ == "At"` 且 `str(getattr(comp, "qq", "") or "").strip().lower() == "all"`。
- **`mentions_other`**：对 `type(comp).__name__ == "At"`，提取 `qq = str(getattr(comp, "qq", "") or "").strip()`；若 `qq` 非空、`qq.lower() != "all"` 且（`bot_self_id == ""` 或 `qq != bot_self_id`），则 `mentions_other = True`。
- **`reply_to_other`**：对 `type(comp).__name__ == "Reply"`，提取被引用消息发送者 ID（优先 `getattr(comp, "sender_id", None)`，缺失则回退 `getattr(comp, "qq", None)`）。**防误判守卫**：若提取值为 `None`、`""`、`0` 或 `"0"`（或去首尾空白后为 `""` / `"0"`），必须视作“发送者未知”，**严禁误判为 `reply_to_other = True`**；仅当提取值有效且不等于 `bot_self_id` 时才置 `reply_to_other = True`。
- **`has_image`**：组件链中存在 `type(comp).__name__ == "Image"` 时为 `True`。
- **`plain_text`**：仅汇总组件链中 `Plain` 组件文本（空链时回退 `event.message_str`），不含 `[表情]`/`[语音]`/`[文件]` 等非图片媒体占位符，确保无文本的纯表情/纯语音/纯文件消息可被 `empty_or_punctuation` 准确拦截。

---

## 3. AstrBot v4.30.5 三大钩子契约与时序（`main.py`）

`main.py` 是唯一允许导入 `astrbot.*` 的装配根模块，通过 AstrBot 标准插件机制注册 3 个生命周期钩子方法。

### 3.1 三钩子注册清单

| 钩子 | 装饰器契约与返回形态 | 优先级 | 职责摘要 | 强制红线 |
|---|---|---|---|---|
| **Hook 1：群消息采集与续聊触发** | `@filter.event_message_type(EventMessageType.GROUP_MESSAGE)`<br>异步生成器 `AsyncIterator[ProviderRequest]` | 默认（`0`） | 保留全部 `v0.1.0` 重置检测（同步清缓冲游标与粘性窗口）、命令/空消息过滤、缓冲写入与 `_ga_record_seq`；`followup_enable=False` 时零额外开销直接 `return`（不 `yield`）；开启时执行防双回复、`(group_key, sender_id)` `in_flight` 防重入、功能 2 硬规则、可选功能 3 意图门禁并 `yield event.request_llm(...)` | 绝不调用 `event.stop_event()`；不阻断异常；禁同传非空 `contexts`；缺失 `conversation` 时跳过不新建 |
| **Hook 2：LLM 请求注入** | `@filter.on_llm_request(priority=-10)` | **`-10`**（晚于内置 `astrbot` 的 `0`） | 热读取配置；私聊仅可选注入无状态身份块且禁碰缓冲；群聊标记 `_ga_llm_triggered`，可选剥离内置 `group_icl` 块，拉取增量并注入身份块与群背景块（对 Hook 1 `yield` 触发的续聊请求自动生效） | 绝不调用 `event.stop_event()`；非群聊严禁访问 `GroupRingBuffer` 或 `FollowupTracker` |
| **Hook 3：粘性窗口刷新与回复回写** | `@filter.after_message_sent()` | 默认（`0`） | 首位 `_ga_llm_triggered is not True` 零分配短路；群聊下若 `followup_enable=True` 且 `result is not None` 则刷新 `followup_tracker.mark_bot_replied(...)`（**解耦于 `record_bot_replies`**）；若 `record_bot_replies=True` 且正文非空再写入缓冲并推进当前 `umo` 游标 | 绝不调用 `event.stop_event()`；严禁记录指令回执；严禁推进其他群友游标；**流式输出模式（`streaming_response: true`）下宿主不触发本钩子** |

### 3.2 完整交互时序图

#### 3.2.1 多人隔离共享视野主流程（`v1.0` / `v1.1` 基线）

```mermaid
sequenceDiagram
    participant MemberA as Group Member A
    participant MemberB as Group Member B
    participant Bus as AstrBot EventBus (unique_session=true)
    participant Adapter as Plugin main.py (Layer 4)
    participant Buffer as GroupRingBuffer (platform_id:group_id)
    participant LLM as LLM Provider

    MemberA->>Bus: 1. Public group message or @bot
    Bus->>Adapter: Hook 1: GROUP_MESSAGE(event)
    Adapter->>Adapter: Check /reset or /new first, then filter commands and blank
    Adapter->>Buffer: append_user_message(group_key, sender_id, tag, text, umo_A) -> seq=101
    Adapter->>Bus: event.set_extra(_ga_record_seq, 101)

    alt LLM triggered for Member A
        Bus->>Adapter: Hook 2: on_llm_request(event, req) [priority=-10]
        Adapter->>Adapter: Get cached _CompiledRuntime, set _ga_llm_triggered=True
        Adapter->>Adapter: Strip builtin group_icl parts if enabled (in-place append if none)
        Adapter->>Buffer: fetch_delta(group_key, umo_A, exclude_seq=101, is_fresh_session)
        Buffer-->>Adapter: delta records via O(1) fast-exit or O(k) reversed scan
        Adapter->>Bus: Append TextPart(identity_block) and TextPart(group_context_block)
        Bus->>LLM: Send isolated history + shared group context + identity block
        LLM-->>Bus: Reply to Member A
        Bus->>MemberA: Deliver group reply
        Bus->>Adapter: Hook 3: after_message_sent(event)
        Adapter->>Adapter: Short-circuit first if _ga_llm_triggered is not True
        Adapter->>Adapter: Refresh FollowupTracker if followup_enable and result is not None
        Adapter->>Buffer: append_bot_reply(group_key, umo_A, bot_name, tag_A, reply) -> seq=102
        Note over Buffer: Advances ONLY umo_A LRU cursor to 102, umo_B cursor unchanged
    end

    MemberB->>Bus: 2. Follow-up message by Member B
    Bus->>Adapter: Hook 1: append_user_message -> seq=103
    Bus->>Adapter: Hook 2: fetch_delta(group_key, umo_B, exclude_seq=103)
    Buffer-->>Adapter: Returns seq=101 (Member A) and seq=102 (Bot -> Member A)
```

#### 3.2.2 两级漏斗免唤醒续聊时序图（`v1.2` 新增）

```mermaid
sequenceDiagram
    participant User as Group User (in active window)
    participant Bus as AstrBot EventBus
    participant Adapter as Plugin main.py (Hook 1 AsyncIterator)
    participant Core as core/followup.py + GroupRingBuffer
    participant GateLLM as Fast Intent Provider (persist=False)
    participant MainLLM as Main LLM Provider

    User->>Bus: Follow-up group message without @bot
    Bus->>Adapter: Hook 1: on_group_message(event)
    Adapter->>Core: append_user_message(...) -> seq=104, set _ga_record_seq=104
    Adapter->>Adapter: Check followup_enable, anti-double-reply, in_flight[(group_key, sender_id)]
    Adapter->>Core: evaluate_followup_candidate(candidate, settings, tracker)
    Core-->>Adapter: FollowupDecision(allowed=True, needs_intent_gate=True)

    opt Function 3: Optional Fast Intent Gate
        Adapter->>Core: buffer.peek_recent(group_key, limit) [read-only, no lock]
        Adapter->>Core: build_intent_gate_prompt(..., exclude_seq=104)
        Adapter->>GateLLM: asyncio.wait_for(text_chat(persist=False, request_max_retries=1), timeout)
        GateLLM-->>Adapter: "YES"
        Adapter->>Core: parse_intent_gate_answer("YES") -> allowed=True (intent_yes)
    end

    Adapter->>Bus: get_curr_conversation_id & get_conversation (skip if missing)
    Adapter->>Adapter: Convert Image paths with per-image fallback, set _ga_followup_triggered=True
    Adapter-->>Bus: yield event.request_llm(prompt, session_id, image_urls, conversation=conv)
    Note over Adapter: Release in_flight in finally block
    Bus->>Adapter: Hook 2: on_llm_request(event, req) [normal identity + delta context injection]
    Bus->>MainLLM: Execute main LLM with isolated conversation
    MainLLM-->>Bus: Main reply
    Bus->>User: Deliver reply
    Bus->>Adapter: Hook 3: after_message_sent(event)
    Adapter->>Core: mark_bot_replied(group_key, sender_id, is_followup=True) [consecutive_turns + 1]
```

### 3.3 三钩子最优零分配短路顺序（`v1.2` 契约）

`main.py` 在装配根持有长期复用的单一实例：`ConfigSnapshotCache`、`GroupRingBuffer`、`FollowupTracker`、无状态 `MessageFormatter` 单例、无状态 `PromptBuilder` 单例、不可变 `_CompiledRuntime(settings, identity_resolver)`，以及按 `(group_key, sender_id)` 维度的异步防重入集合 `_followup_in_flight: set[tuple[str, str]]`。钩子统一通过 `_get_runtime()` 调用 `cache.get_or_parse(self.config)`；**仅当 `changed is True` 时**才重建 `_CompiledRuntime`，且仅在 `settings.buffer_max_size != buffer.max_size` 时执行一次 `buffer.resize(...)`。

各钩子必须严格按以下短路顺序执行，确保高频非目标事件达到零不必要分配：

1. **Hook 1（`on_group_message` → `AsyncIterator[ProviderRequest]`）最优顺序**：
   - 调用 `_get_runtime()` 获取 `(settings, resolver)`（缓存命中 O(1)；仅配置变更且容量变化时才调 `buffer.resize`）；
   - 若 `not settings.enabled` → 立即 `return`；
   - 提取并判空 `group_id`；调用 `is_group_enabled(settings, platform_id, group_id)` 为假 → 立即 `return`；
   - 构造并全流程复用**单个** `group_key = make_group_key(platform_id, group_id)`（严禁重复拼接）；
   - **优先重置检测**：调用 `formatter.detect_reset_command(...)`（`startswith("/")` O(1) 快拒）；命中 `/reset` 或 `/new` 即**同时**调用 `buffer.reset_cursor(group_key, umo)` 与 `followup_tracker.clear_user(group_key, sender_id)` 并 `return`；
   - 若 `event.get_extra("handlers_parsed_params")` 为真 → 立即 `return`；
   - 调用 `formatter.format_components(...)`；若 `normalized.should_record` 为真，延迟解析 `sender_tag = resolver.lookup_display_tag(sender_id, sender_name)`，写入 `buffer.append_user_message(...)` 并写入 `event.set_extra("_ga_record_seq", seq)`；
   - **续聊关闭态零开销短路**：若 `not settings.followup_enable` → 立即 `return`（不执行 `yield`；在 AstrBot v4.30.5 `call_handler` 对异步生成器的迭代语义下，不 `yield` 即与普通协程 `return` 100% 等价，零额外开销）；
   - **防双回复守卫（前置）**：检查宿主是否已存在发送结果/发送操作（`_has_send_oper`）或 `event.is_stopped()` 为真或 `event.is_at_or_wake_command` 为真，任一成立立即 `return`；
   - **并发防重入守卫**：若 `not sender_id` → `return`；构造 `flight_key = (group_key, sender_id)`，若 `flight_key in self._followup_in_flight` → 立即 `return`；否则加入集合，后续逻辑全部包裹在 `try ... finally: self._followup_in_flight.discard(flight_key)` 内；
   - **功能 2 硬规则漏斗**：解析发送者身份 `identity = resolver.resolve(sender_id, sender_name)`，按第 2.6.3 节抽取规范构造 `FollowupCandidateInput`，调用 `decision = evaluate_followup_candidate(candidate, settings, self._followup_tracker)`；若 `not decision.allowed` → `return`；
   - **功能 3 可选轻量意图门禁（仅当 `decision.needs_intent_gate is True`）**：
     - 同步调用 `recent = self._buffer.peek_recent(group_key, limit=settings.followup_intent_context_messages)` 获取只读快照（跨越 `await` 前完成，绝不持锁、不建桶、不改游标）；
     - 调用 `prompt = build_intent_gate_prompt(recent, current_sender_tag=identity.display_tag, current_message_text=..., bot_display_name=settings.bot_display_name, exclude_seq=record_seq)`；
     - 通过 `provider = self.context.get_provider_by_id(settings.followup_intent_provider_id)` 获取指定轻量提供商（若 `followup_intent_provider_id` 为空或返回 `None`，按 `settings.followup_intent_fallback_allow` 决定放行或 `return`）；
     - 调用 `await asyncio.wait_for(provider.text_chat(prompt=prompt, session_id=uuid.uuid4().hex, persist=False, request_max_retries=1), timeout=settings.followup_intent_timeout_seconds)`；
     - 若超时（`asyncio.TimeoutError`）或抛出异常：记录脱敏警告，按 `settings.followup_intent_fallback_allow` 决定放行或 `return`；
     - 正常返回后提取模型文本并调用 `gate = parse_intent_gate_answer(raw_text)`；若 `not gate.allowed`（含 `intent_no` 与 `intent_unparseable`）→ 立即 `return`（**严禁对 `intent_unparseable` 应用 `followup_intent_fallback_allow`**）；
   - **主模型续聊触发**：
     - 再次复核防双回复守卫（`_has_send_oper` / `event.is_stopped()`），防止异步门禁挂起期间事件状态已变化；
     - 通过宿主 `conv_mgr = self.context.conversation_manager` 获取 `cid = await conv_mgr.get_curr_conversation_id(event.unified_msg_origin)` 与 `conv = await conv_mgr.get_conversation(event.unified_msg_origin, cid)`；**若 `cid` 或 `conv` 缺失则安全跳过直接 `return`（严禁自动新建会话）**；
     - 抽取消息中的 `Image` 组件，逐个执行 `await img.convert_to_file_path()`（单张转换失败时容错跳过该图并记录脱敏日志，不阻断整体续聊）组装 `image_urls`；
     - 写入 `event.set_extra("_ga_followup_triggered", True)`；
     - 执行 `yield event.request_llm(prompt=..., session_id=event.session_id, image_urls=image_urls, conversation=conv)`（**严禁同时传入非空 `contexts`**，避免与宿主基于 `conversation` 加载的历史冲突）。
2. **Hook 2（`on_llm_request(priority=-10)`）最优顺序**：
   - 调用 `_get_runtime()` 获取 `(settings, resolver)`；若 `not settings.enabled` → 立即返回；
   - 提取 `group_id` 判定是否群聊：
     - **私聊 / 非群聊分支**：**最先**检查 `if not (settings.inject_identity_reminder and settings.inject_identity_in_private): return`（零分配快退，绝不构造 `SenderIdentity`，绝不访问 `GroupRingBuffer` 或 `FollowupTracker`）；满足时才解析身份并原地追加 `TextPart`；
     - **群聊分支**：调用 `is_group_enabled(...)` 为假 → 立即返回；构造并复用单个 `group_key`；写入 `event.set_extra("_ga_llm_triggered", True)`；拉取 `delta = buffer.fetch_delta(...)`；仅当 `settings.inject_identity_reminder` 为真时才调用 `resolver.resolve(...)`（关闭时直接传 `identity=None`）；调用 `prompt_builder.build(...)`；当 `blocks.strip_builtin_indices == ()` 时**直接原地追加**（`parts.append(TextPart(text=t))`，零列表复制），仅存在待剥离索引时才重建过滤后的列表并追加。
3. **Hook 3（`on_after_message_sent`）最优顺序**：
   - **首位零分配短路**：最先执行 `if event.get_extra("_ga_llm_triggered") is not True: return`（单次字典查找瞬间过滤全部命令回执、私聊发送、工具静默回复与非目标群消息，免去读取配置缓存与解析结果链）；
   - 调用 `_get_runtime()` 获取 `(settings, resolver)`；若 `not settings.enabled` → 立即返回；
   - 校验 `MessageType.GROUP_MESSAGE`、非空 `group_id` 与 `is_group_enabled(...)`；构造并复用单个 `group_key`；
   - 读取 `result = event.get_result()`；
   - **粘性窗口刷新（解耦于 `record_bot_replies`）**：若 `settings.followup_enable is True` 且 `result is not None` 且 `sender_id` 非空，立即调用 `self._followup_tracker.mark_bot_replied(group_key, sender_id, is_followup=(event.get_extra("_ga_followup_triggered") is True))`（即使 `record_bot_replies=False`，粘性窗口也正常刷新）；
   - **群缓冲回写**：若 `not settings.record_bot_replies` → 返回；提取并清洗 `result` 正文，若正文为空 → 立即返回；延迟解析被回复目标 `reply_to_tag = resolver.lookup_display_tag(...)`，复用同一个 `group_key` 调用 `buffer.append_bot_reply(...)` 写入并原子推进目标 `umo` 游标。
   - **上游流式输出限制声明**：在 AstrBot v4.30.5 中，若宿主开启 `streaming_response: true`，框架不会触发 `after_message_sent` 钩子；因此群回复回写与连续对话粘性窗口刷新仅适用于默认非流式场景。

---

## 4. 事件扩展状态流转（`event.extra`）

插件通过 AstrBot 标准 `event.set_extra(key, value)` / `event.get_extra(key)` 在同一事件生命周期的三个钩子间传递瞬时状态（不持久化、不污染跨事件数据）：

| Key 名称 | 写入钩子 | 类型与取值 | 读取钩子与用途 |
|---|---|---|---|
| `_ga_record_seq` | Hook 1 (`GROUP_MESSAGE`) | `int`（正整数序号） | Hook 2 (`on_llm_request`) 作为 `exclude_seq` 传入 `fetch_delta`，同时供 Hook 1 功能 3 传入 `build_intent_gate_prompt(..., exclude_seq=...)`，防止当前用户发言重复出现 |
| `_ga_llm_triggered` | Hook 2 (`on_llm_request`，仅群聊分支) | `bool`（固定写入 `True`） | Hook 3 (`after_message_sent`) 强守卫条件：必须满足 `event.get_extra("_ga_llm_triggered") is True` 才刷新粘性窗口或记录机器人回复，彻底排除 `/reset`、`/sid`、查询卡片或其他非 LLM 插件的回执消息 |
| `_ga_followup_triggered` | Hook 1 (`GROUP_MESSAGE`，仅两级漏斗通过即将 `yield event.request_llm(...)` 前) | `bool`（固定写入 `True`） | Hook 3 (`after_message_sent`) 判定 `is_followup` 参数：`True` 时调用 `mark_bot_replied(..., is_followup=True)` 递增 `consecutive_turns`，非 `True` 时传 `is_followup=False` 重置为 `0` |

**顺序与缺失兜底**：
- 若消息未经过 Hook 1 入缓冲（例如极端事件源或过滤跳过），`event.get_extra("_ga_record_seq")` 为 `None`，Hook 2 仍正常运行并向 `fetch_delta` 传入 `exclude_seq=None`。
- 若消息未进入 Hook 2（例如纯命令执行），`event.get_extra("_ga_llm_triggered")` 为 `None`（非 `True`），Hook 3 必然跳过不落库也不刷新粘性窗口。
- 若消息经原生 `@机器人` / 唤醒词触发，`event.get_extra("_ga_followup_triggered")` 为 `None`（非 `True`），Hook 3 正常将 `consecutive_turns` 重置为 `0` 开启新粘性窗口。

---

## 5. `/reset` 与 `/new` 双保险恢复机制

当群成员执行 `/reset` 或 `/new` 清空隔离会话历史后，若其游标仍停留在高序号或旧粘性窗口未清除，下一轮对话将丢失近期群聊脉络或被旧窗口误触发免唤醒续聊。本插件通过**双保险机制**确保会话重置后行为干净可预测：

1. **第一重保险（主动清游标与粘性窗口 — Hook 1 优先拦截检测）**：
   - 在 Hook 1 处理群消息时，**必须最先**调用 `formatter.detect_reset_command(...)` 检查 `/reset` 与 `/new`（位于 `handlers_parsed_params` 过滤与 `/` 前缀过滤之前，避免被提前跳过）。
   - 一旦命中：调用 `buffer.reset_cursor(group_key, umo)` 删除该 `(group_key, umo)` 游标，**并同步调用 `followup_tracker.clear_user(group_key, sender_id)` 清理该用户的连续对话粘性窗口**，随后立即 `return`（绝不将该命令写入群缓冲，也绝不调用 `event.stop_event()`，确保 AstrBot 自身正常执行重置命令）。
   - **关键价值**：即便该人设配置了非空的 `begin_dialogs`（导致重置后 `req.contexts` 长度仍不为 `0`），由于该 `umo` 游标已被删除，下一轮 `fetch_delta` 仍会命中“无游标”分支并准确回补最近 `initial_inject_messages` 条群背景；同时旧粘性窗口已归零，避免重置后随口一句被误当成旧话题续聊。
2. **第二重保险（空历史兜底检测 — Hook 2）**：
   - 在 Hook 2 构造 `fetch_delta` 参数时，计算 `is_fresh_session = not bool(req.contexts)`。
   - 即使会话是通过 AstrBot WebUI 后台清空或其他第三方重置指令清空（未经过群内 `/reset` / `/new`），只要 `req.contexts` 为空，同样触发 `is_fresh_session=True` 分支完成首次回补。

---

## 6. 关键边界场景与配置热更新契约

| 边界场景 | 规范处理策略 |
|---|---|
| **空 `group_id` 兜底** | Hook 1 与 Hook 3 中若 `(event.get_group_id() or "").strip() == ""`，立即安全返回；Hook 2 中将其视为非群聊分支，严禁访问 `GroupRingBuffer` 或 `FollowupTracker` |
| **私聊 / 非群聊消息** | Hook 1 与 Hook 3 不处理；Hook 2 严禁读写 `GroupRingBuffer` 或 `FollowupTracker`，仅在 `settings.inject_identity_reminder and settings.inject_identity_in_private` 为真时注入无状态身份判定块 |
| **斜杠指令与已被解析的命令** | Hook 1 在完成 `/reset`、`/new` 检查后，若 `event.get_extra("handlers_parsed_params")` 为真或 `normalized.is_command` 为真，跳过记录与续聊；Hook 3 因无 `_ga_llm_triggered is True` 同样跳过回执 |
| **回复结果为空或仅静默工具调用** | Hook 3 中若 `result is not None` 且 `followup_enable=True` 仍可按契约刷新粘性窗口；群缓冲回写仅在 `record_bot_replies=True` 且经 `MessageFormatter` 清洗后正文非空时写入并推进游标 |
| **多群隔离** | 缓冲字典、游标字典与 `FollowupTracker` 均以 `group_key = f"{platform_id}:{group_id}"` 为键；同平台不同群、不同平台同群号严格隔离 |
| **配置热生效（无需重启）** | 通过 `ConfigSnapshotCache.get_or_parse(self.config)` 计算 27 项配置值级指纹（覆盖原地修改 `list`，如 `partner_ids` 与 `followup_exclude_prefixes`）：未变更时 O(1) 复用不可变 `_CompiledRuntime`；WebUI 修改任意配置项后指纹即刻失效，下一条消息立即热生效 |
| **`buffer_max_size` 热缩扩容与有界内存** | 仅在 `ConfigSnapshotCache` 报告 `changed=True` 且 `settings.buffer_max_size != buffer.max_size` 时调用 `buffer.resize(...)`：缩容保留最新 N 条、扩容保留全部已有记录，`_seq_counter` 与活跃游标不被清空；同时 `GroupRingBuffer` 与 `FollowupTracker` 均受 `max_groups=1024` 与单群 `512` 条上限的双层有界 LRU 保护，超限时确定性淘汰最久不活跃条目 |
| **防双回复与并发防重入（`v1.2`）** | Hook 1 前置与 `await` 后双次检查 `_has_send_oper` / `event.is_stopped()` / `is_at_or_wake_command`；以 `(group_key, sender_id)` 维护 `_followup_in_flight` 并在 `try/finally` 无条件释放，杜绝并发连发导致的双回复 |
| **功能 3 异常与不可解析差异化降级（`v1.2`）** | 仅在 Provider 缺失、超时或推理抛异常时按 `followup_intent_fallback_allow` 降级；当小模型正常返回但输出不可解析（`intent_unparseable`）时一律安全拒绝（`allowed=False`），不走 `fallback_allow` |
| **隔离会话对象缺失（`v1.2`）** | 当 `conversation_manager.get_curr_conversation_id` 或 `get_conversation` 返回空/缺失时，安全跳过续聊触发，严禁自动新建会话 |
| **纯图片续聊与图片转换容错（`v1.2`）** | 硬规则允许 `has_image=True` 跳过 `empty_or_punctuation`；Hook 1 逐张调用 `Image.convert_to_file_path()`，单项异常安全跳过该图而不阻断文本续聊 |
| **AstrBot v4.30.5 流式输出限制（`v1.2`）** | 当宿主开启 `streaming_response: true` 时 `after_message_sent` 钩子不触发，粘性窗口不会刷新且群回复不会回写；默认非流式模式正常工作 |
| **运行态异常隔离** | 三个钩子各自在最外层捕获 `Exception`，仅记录脱敏诊断日志并安全返回（Hook 1 确保 `finally` 释放 `in_flight`），绝不中断 AstrBot 主消息管道 |
