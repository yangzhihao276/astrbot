# 02 数据模型、配置 Schema 与脱敏契约

> **文档归属**：权威设计事实源（SSOT）  
> **插件版本**：`v0.2.0`  
> **契约版本**：`CONTRACT_VERSION = "1.2"`（向后兼容 `1.1` / `1.0`）  
> **适用阶段**：Wave 0（清单与 Schema）、Wave 1（模型与配置解析）、Wave 2~3（全模块消费）、Wave 5（`v0.2.0` 免唤醒续聊与轻量意图门禁）

本文冻结 `astrbot_plugin_group_awareness` 的全部核心数据结构、不变量、`group_key` 命名规范、`_conf_schema.json` 27 项配置键及脏值兜底规则、`metadata.yaml` 元信息契约，以及全仓脱敏规范。

---

## 1. 契约版本规范

`core/models.py` 必须导出显式契约版本常量：

```python
from typing import Final

CONTRACT_VERSION: Final[str] = "1.2"
```

- 全部 **10 个核心跨层 DTO**（既有 6 个：`UserProfile`、`SenderIdentity`、`GroupRecord`、`PluginSettings`、`NormalizedMessage`、`PromptBlocks`；`v1.2` 新增 4 个：`FollowupState`、`FollowupCandidateInput`、`FollowupDecision`、`IntentGateDecision`）均**强制声明 `@dataclass(frozen=True, slots=True)`**，消除逐实例 `__dict__` 内存开销并加速热路径属性访问；禁止在模块间传递裸 `dict` 或 AstrBot 宿主对象（如 `AstrMessageEvent`、`ProviderRequest`、`AstrBotConfig`）。
- `core/models.py` 仅允许导入 Python 3.11+ 标准库（`dataclasses`, `types`, `typing`）。

---

## 2. 核心不可变数据模型与 DTO 契约（`core/models.py`）

### 2.1 `RoleType` 与 `FollowupScopeType`
发送者或记录归属角色字面量类型：

```python
from typing import Literal, TypeAlias

RoleType: TypeAlias = Literal["partner", "known", "member", "bot"]
FollowupScopeType: TypeAlias = Literal["partner_only", "all"]
```

`RoleType` 取值约定：

| 取值 | 含义 | 触发来源 |
|---|---|---|
| `"partner"` | 亲密伴侣 | `sender_id` 精确命中 `PluginSettings.partner_ids` |
| `"known"` | 已备注熟人/群友 | 未命中 `partner_ids`，但精确命中 `PluginSettings.user_profiles` |
| `"member"` | 普通群友 | 其余普通用户 |
| `"bot"` | 机器人自身 | 仅用于机器人群回复记录标注 |

`FollowupScopeType` 取值约定（`v1.2` 新增）：

| 取值 | 含义 | 行为约束 |
|---|---|---|
| `"partner_only"` | 仅伴侣免唤醒续聊（默认） | 仅当 `sender_role == "partner"` 时允许进入连续对话粘性窗口判定，普通/已备注群友短路返回 `scope_excluded` |
| `"all"` | 全员独立窗口免唤醒续聊 | 群内全部合法发言者均可基于各自的 `(group_key, sender_id)` 独立粘性窗口参与免唤醒续聊 |

### 2.2 `UserProfile`
已备注群友的外号与关系说明结构（源自 `user_profiles_json` 解析结果）：

```python
@dataclass(frozen=True, slots=True)
class UserProfile:
    alias: str = ""
    note: str = ""
```

**不变量**：
- `alias` 与 `note` 均为去首尾空白后的字符串（允许其中一个为空，但两者均为空的无效条目在 `core/config.py` 解析阶段即应丢弃，避免将无任何备注的用户误标为 `"known"`）。

### 2.3 `SenderIdentity`
经 `IdentityResolver` 判定后的发送者身份 DTO：

```python
@dataclass(frozen=True, slots=True)
class SenderIdentity:
    user_id: str
    nickname: str
    role: RoleType
    alias: str = ""
    note: str = ""

    @property
    def display_tag(self) -> str:
        """生成群聊流水中使用的紧凑展示标签。"""
        ...
```

**字段与 `display_tag` 规则不变量**：
- `user_id`：平台原始 User ID（如 QQ 官机 OpenID，去首尾空白；不可伪造）。
- `nickname`：平台提供的显示昵称（去首尾空白，允许为空字符串）。
- `base = self.nickname.strip() or (self.user_id[:8] if self.user_id else "unknown")`
- `display_tag` 严格按以下优先级生成：
  1. `role == "partner"` → `f"{base}(伴侣)"`（例如 `<PARTNER_NICKNAME>(伴侣)`）
  2. `role == "known"` 且 `alias` 非空 → `f"{base}({self.alias})"`（例如 `<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>)`）
  3. 其余（包括 `role == "known"` 但仅配置 `note` 未配置 `alias`、`role == "member"`、`role == "bot"`）→ `base`

### 2.4 `GroupRecord`
全群共享环形缓冲区中的单条只读发言记录（`v1.1` 新增派生预渲染字段 `rendered_line`）：

```python
@dataclass(frozen=True, slots=True)
class GroupRecord:
    seq: int
    timestamp: str
    sender_id: str
    sender_tag: str
    is_bot: bool
    reply_to_tag: str
    content: str
    umo: str
    rendered_line: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.is_bot:
            line = (
                f"[{self.timestamp}] {self.sender_tag}(你) -> {self.reply_to_tag}: {self.content}"
                if self.reply_to_tag
                else f"[{self.timestamp}] {self.sender_tag}(你): {self.content}"
            )
        else:
            line = f"[{self.timestamp}] {self.sender_tag}: {self.content}"
        object.__setattr__(self, "rendered_line", line)
```

**字段不变量**：
| 字段 | 类型 | 约束与语义 |
|---|---|---|
| `seq` | `int` | 群内单调严格递增正整数（从 `1` 开始），跨扩容/缩容永不回退 |
| `timestamp` | `str` | 本地时区 `HH:MM:SS` 格式（长度 8，如 `"21:10:04"`） |
| `sender_id` | `str` | 发言者真实 User ID；机器人回复记录固定可使用 `"__bot__"` 或机器人自身 ID |
| `sender_tag` | `str` | 普通发言为 `SenderIdentity.display_tag`；机器人回复为 `settings.bot_display_name` |
| `is_bot` | `bool` | `True` 表示机器人自身经 LLM 发出的群回复；`False` 表示群成员发言 |
| `reply_to_tag` | `str` | `is_bot=True` 时为被回复目标的 `display_tag`；`is_bot=False` 时必须为 `""` |
| `content` | `str` | 清洗截断后的单行非空文本（禁止包含 `\r` 或 `\n`） |
| `umo` | `str` | 产生该条记录的原始 `event.unified_msg_origin` |
| `rendered_line` | `str`（派生只读，`init=False, repr=False, compare=False`） | `__post_init__` 中按冻结格式一次预计算的单行展示文本；下游 `PromptBuilder` 直接消费，零重复拼接，且不破坏 `v1.0` 构造签名与相等性比较 |

### 2.5 `PluginSettings`
由 `core/config.py` 从宿主配置映射解析出的**不可变强类型配置快照**（保留全部 17 项既有冻结字段，在 `v1.2` 追加 10 项续聊与轻量意图门禁配置字段及 `followup_exclude_prefixes_lower` 派生只读元组）：

```python
@dataclass(frozen=True, slots=True)
class PluginSettings:
    enabled: bool = True
    buffer_max_size: int = 80
    max_inject_messages: int = 25
    initial_inject_messages: int = 15
    max_chars_per_message: int = 160
    record_bot_replies: bool = True
    bot_display_name: str = "助手"
    strip_builtin_group_context: bool = True
    inject_identity_reminder: bool = True
    inject_identity_in_private: bool = True
    partner_ids: tuple[str, ...] = ()
    partner_label: str = "亲密伴侣"
    partner_hint: str = (
        "当前发言者是你的亲密伴侣（并非普通群友）。"
        "即使在公开群聊中也要立刻认出对方，语气自然熟稔、适当偏袒护短。"
    )
    member_hint: str = (
        "当前发言者是普通群友，请保持公开群聊应有的分寸与距离，勿当作亲密伴侣对待。"
    )
    user_profiles: Mapping[str, UserProfile] = field(
        default_factory=lambda: MappingProxyType({})
    )
    group_whitelist: tuple[str, ...] = ()
    group_blacklist: tuple[str, ...] = ()
    # v1.2 新增：功能 2 连续对话粘性窗口 + 功能 3 可选轻量小模型意图门禁
    followup_enable: bool = False
    followup_scope: FollowupScopeType = "partner_only"
    followup_window_seconds: int = 60
    followup_max_turns: int = 5
    followup_exclude_prefixes: tuple[str, ...] = ()
    followup_intent_gate_enable: bool = False
    followup_intent_provider_id: str = ""
    followup_intent_context_messages: int = 5
    followup_intent_timeout_seconds: float = 3.0
    followup_intent_fallback_allow: bool = False
    # 派生只读索引（init=False, repr=False, compare=False）
    partner_id_set: frozenset[str] = field(init=False, repr=False, compare=False)
    group_whitelist_set: frozenset[str] = field(init=False, repr=False, compare=False)
    group_blacklist_set: frozenset[str] = field(init=False, repr=False, compare=False)
    followup_exclude_prefixes_lower: tuple[str, ...] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "partner_id_set", frozenset(self.partner_ids))
        object.__setattr__(self, "group_whitelist_set", frozenset(self.group_whitelist))
        object.__setattr__(self, "group_blacklist_set", frozenset(self.group_blacklist))
        object.__setattr__(
            self,
            "followup_exclude_prefixes_lower",
            tuple(prefix.lower() for prefix in self.followup_exclude_prefixes),
        )
```

**关键不变量（经 `parse_plugin_settings` 强制保证）**：
- `10 <= buffer_max_size <= 500`
- `1 <= max_inject_messages <= buffer_max_size`
- `1 <= initial_inject_messages <= max_inject_messages`
- `20 <= max_chars_per_message <= 2000`
- `bot_display_name`、`partner_label`、`partner_hint`、`member_hint` 均非空字符串
- `partner_ids`、`group_whitelist`、`group_blacklist`、`followup_exclude_prefixes` 均为去重、去空白、忽略空项后的不可变 `tuple[str, ...]`
- `followup_scope` 严格限定为 `"partner_only"` 或 `"all"`
- `5 <= followup_window_seconds <= 600`
- `1 <= followup_max_turns <= 20`
- `followup_intent_provider_id` 为去首尾空白后的字符串（允许空串表示未配置）
- `1 <= followup_intent_context_messages <= 12`
- `0.5 <= followup_intent_timeout_seconds <= 15.0`（且为有限实数，拒绝 `bool`、`NaN`、`±inf`）
- `partner_id_set`、`group_whitelist_set`、`group_blacklist_set`、`followup_exclude_prefixes_lower` 均在 `__post_init__` 中通过 `object.__setattr__` 自动同步生成，且均标记 `init=False, repr=False, compare=False` 以 100% 向后兼容构造与比较语义
- `user_profiles` 为只读 `MappingProxyType[str, UserProfile]`（外层无法原地修改），对应 `_conf_schema.json` 中的 `user_profiles_json`

### 2.6 `NormalizedMessage`
由 `core/formatter.py` 对消息组件链归一化后输出的不可变 DTO：

```python
@dataclass(frozen=True, slots=True)
class NormalizedMessage:
    text: str
    is_command: bool = False
    is_reset_command: bool = False
    truncated: bool = False
    has_media: bool = False

    @property
    def should_record(self) -> bool:
        return (not self.is_command) and bool(self.text.strip())
```

**不变量**：
- `is_reset_command=True` 时必有 `is_command=True`，因此 `should_record` 必为 `False`。
- `text` 中不得包含换行符 `\r` / `\n`。
- 纯媒体消息（例如仅含 `Image` 组件）产出 `text="[图片]"`、`has_media=True`、`is_command=False`，因此 `should_record=True`。

### 2.7 `PromptBlocks`
由 `core/prompt_builder.py` 生成的提示词拼装与剥离决策 DTO：

```python
@dataclass(frozen=True, slots=True)
class PromptBlocks:
    identity_block: str | None = None
    group_context_block: str | None = None
    strip_builtin_indices: tuple[int, ...] = ()

    @property
    def injection_texts(self) -> tuple[str, ...]:
        """按确定顺序直接返回 0/1/2 元素字面量元组（零中间 list 分配）。"""
        if self.identity_block and self.group_context_block:
            return (self.identity_block, self.group_context_block)
        if self.identity_block:
            return (self.identity_block,)
        if self.group_context_block:
            return (self.group_context_block,)
        return ()
```

**不变量**：
- `strip_builtin_indices` 为严格升序、无重复的非负整数索引元组，对应宿主 `req.extra_user_content_parts` 中需剥离的内置残缺群上下文位置。
- 注入顺序严格固定为：先 `identity_block`（若非 `None`），后 `group_context_block`（若非 `None`），且 `injection_texts` 直接返回字面量元组不分配中间列表。

### 2.8 `FollowupState`（`v1.2` 新增）
记录某群内某用户的连续对话粘性窗口状态（由 `FollowupTracker` 维护）：

```python
@dataclass(frozen=True, slots=True)
class FollowupState:
    last_bot_reply_ts: float
    consecutive_turns: int = 0
```

**不变量**：
- `last_bot_reply_ts` 必须来自单调时钟（`time.monotonic()` 或单测注入的虚拟单调时钟），单位为秒。
- `consecutive_turns >= 0`：经正常显式唤醒完成回复后重置为 `0`；每次经免唤醒续聊触发并完成回复后自增 `+1`。

### 2.9 `FollowupCandidateInput`（`v1.2` 新增）
由 Layer 4（`main.py`）从宿主消息事件中提取并传递给 Layer 2（`core/followup.py`）的候选续聊评估输入 DTO：

```python
@dataclass(frozen=True, slots=True)
class FollowupCandidateInput:
    group_key: str
    sender_id: str
    sender_role: RoleType
    plain_text: str
    normalized_text: str
    has_image: bool = False
    is_at_or_wake: bool = False
    is_command: bool = False
    mentions_other: bool = False
    mentions_all: bool = False
    reply_to_other: bool = False
    bot_self_id: str = ""
```

**字段语义**：
| 字段 | 类型 | 语义说明 |
|---|---|---|
| `group_key` | `str` | 规范化群隔离键（`f"{platform_id}:{group_id}"`） |
| `sender_id` | `str` | 发送者真实平台 User ID（去首尾空白） |
| `sender_role` | `RoleType` | 由 `IdentityResolver` 判定的发送者角色 |
| `plain_text` | `str` | 仅由消息链中 `Plain` 文本提取并规整后的纯用户文本（不含 `[表情]`/`[语音]`/`[文件]` 等占位符，供前缀排除与无意义文本判定使用） |
| `normalized_text` | `str` | 经 `MessageFormatter` 归一化后的完整单行消息文本 |
| `has_image` | `bool` | 消息是否包含图片组件（纯图片消息允许跳过 `empty_or_punctuation` 拦截） |
| `is_at_or_wake` | `bool` | 宿主是否已判定本条消息命中 `@机器人` 或唤醒词 |
| `is_command` | `bool` | 本条消息是否为斜杠命令或已被宿主解析为命令 |
| `mentions_other` | `bool` | 是否 `@` 了除机器人自身以外的其他群成员 |
| `mentions_all` | `bool` | 是否包含 `@全体成员`（兼容 `AtAll` 与 `At(qq="all")`） |
| `reply_to_other` | `bool` | 是否引用回复了除机器人以外的其他已知成员（未知发送者 `None`/`""`/`0`/`"0"` 必须置 `False`） |
| `bot_self_id` | `str` | 当前机器人自身平台 ID（可为空串） |

### 2.10 `FollowupDecision`（`v1.2` 新增）
由 `core/followup.py` 中 `evaluate_followup_candidate` 输出的功能 2 硬规则漏斗判定结果 DTO：

```python
@dataclass(frozen=True, slots=True)
class FollowupDecision:
    allowed: bool
    reason: str
    needs_intent_gate: bool = False
    remaining_seconds: float = 0.0
    consecutive_turns: int = 0
```

**不变量**：
- 当 `allowed is False` 时，`needs_intent_gate` 恒为 `False`，且 `reason` 必为以下短路原因之一：`disabled`、`already_woken`、`command`、`scope_excluded`、`no_active_window`、`window_expired`、`max_turns_reached`、`mentions_all`、`mentions_other`、`reply_to_other`、`excluded_prefix`、`empty_or_punctuation`。
- 当 `allowed is True` 时，`reason` 恒为 `"passed"`，`needs_intent_gate` 等于 `settings.followup_intent_gate_enable`，`remaining_seconds >= 0.0`。

### 2.11 `IntentGateDecision`（`v1.2` 新增）
功能 3 轻量小模型意图门禁解析或异常降级后的判定结果 DTO：

```python
@dataclass(frozen=True, slots=True)
class IntentGateDecision:
    allowed: bool
    reason: str
    raw_answer: str = ""
    used_fallback: bool = False
```

**不变量**：
- `parse_intent_gate_answer` 产出的 `reason` 严格限定为 `"intent_yes"`（`allowed=True`）、`"intent_no"`（`allowed=False`）或 `"intent_unparseable"`（`allowed=False`），且 `used_fallback` 恒为 `False`。
- Layer 4 仅在 Provider 缺失、超时或推理异常时根据 `followup_intent_fallback_allow` 构造 `used_fallback=True` 的降级决策（详见 [`04_prompt_and_interaction_spec.md`](./04_prompt_and_interaction_spec.md) 第 7.3 节）。

---

## 3. `group_key` 群隔离键规范

为了绕开 `platform_settings.unique_session: true` 对 `event.session_id` 与 `event.unified_msg_origin` 的改写，并防止多平台间相同群号碰撞，所有群级缓存与游标必须使用统一格式构造群主键：

```python
def make_group_key(platform_id: str, group_id: str) -> str:
    """构造规范化多群隔离键。"""
    ...
```

- **标准格式**：`f"{platform_id.strip()}:{group_id.strip()}"`（例如 `<PLATFORM_ID>:<GROUP_ID>`）。
- **空值约定**：
  - 若 `group_id.strip() == ""`（非群聊或适配器异常返回空群号），**禁止**构造 `group_key` 并禁止访问 `GroupRingBuffer`；`make_group_key` 对空 `group_id` 应抛出 `ValueError`，宿主适配层需先判空后跳过。
  - 若 `platform_id.strip() == ""`（极端异常适配器未提供平台 ID），兜底使用 `"default"`（即 `f"default:{group_id.strip()}"`），保证同一群仍可合法隔离而不崩溃。

---

## 4. `_conf_schema.json` 27 项冻结配置契约与校验规则

`_conf_schema.json` 共冻结 **27 个配置键**（既有 17 项保持 100% 向后兼容，第 18~27 项为 `v1.2` 新增的两级漏斗免唤醒续聊配置）。键名、AstrBot WebUI 类型及安全默认值如下表所示，任何实现不得增删或重命名冻结键：

| # | 配置键（冻结） | Schema `type` | 默认值 | 合法范围 / 格式 | 脏值校验与兜底规则（`core/config.py`） |
|---|---|---|---|---|---|
| 1 | `enabled` | `bool` | `true` | 布尔值 | 接受 `bool`；若为字符串按忽略大小写解析 `"true"/"1"/"yes"` 与 `"false"/"0"/"no"`；其余脏值回退 `True` |
| 2 | `buffer_max_size` | `int` | `80` | `[10, 500]` | **拒绝 `bool` 类型**；接受 `int` 或纯整数字符串；解析失败回退 `80`；超界裁剪至 `[10, 500]` |
| 3 | `max_inject_messages` | `int` | `25` | `[1, buffer_max_size]` | 拒绝 `bool`；解析失败回退 `25`；在 `buffer_max_size` 裁剪后级联裁剪至 `[1, buffer_max_size]` |
| 4 | `initial_inject_messages` | `int` | `15` | `[1, max_inject_messages]` | 拒绝 `bool`；解析失败回退 `15`；在 `max_inject_messages` 裁剪后级联裁剪至 `[1, max_inject_messages]` |
| 5 | `max_chars_per_message` | `int` | `160` | `[20, 2000]` | 拒绝 `bool`；解析失败回退 `160`；超界裁剪至 `[20, 2000]` |
| 6 | `record_bot_replies` | `bool` | `true` | 布尔值 | 同 `enabled` 布尔规则；脏值回退 `True` |
| 7 | `bot_display_name` | `string` | `"助手"` | 非空字符串 | 仅接受 `str` 并 `.strip()`；非字符串或空串回退 `"助手"` |
| 8 | `strip_builtin_group_context` | `bool` | `true` | 布尔值 | 同 `enabled` 布尔规则；脏值回退 `True` |
| 9 | `inject_identity_reminder` | `bool` | `true` | 布尔值 | 同 `enabled` 布尔规则；脏值回退 `True` |
| 10 | `inject_identity_in_private` | `bool` | `true` | 布尔值 | 同 `enabled` 布尔规则；脏值回退 `True`（仅允许无状态 ID 身份提醒，**严禁读写群缓冲**） |
| 11 | `partner_ids` | `list` | `[]` | 字符串列表 | **强制默认空列表 `[]` 防硬编码**；仅接受 `list`/`tuple`/`set`，过滤非 `str` 与空白项并保序去重；脏值回退 `()` |
| 12 | `partner_label` | `string` | `"亲密伴侣"` | 非空字符串 | 仅接受 `str` 并 `.strip()`；非字符串或空串回退 `"亲密伴侣"` |
| 13 | `partner_hint` | `text` | 见下方默认文案 | 非空文本 | 仅接受 `str` 并 `.strip()`；非字符串或空串回退默认伴侣提示文案 |
| 14 | `member_hint` | `text` | 见下方默认文案 | 非空文本 | 仅接受 `str` 并 `.strip()`；非字符串或空串回退默认普通群友提示文案 |
| 15 | `user_profiles_json` | `text` | `"{}"` | JSON 对象文本 | 详见第 4.1 节降级规则；解析结果映射到 `PluginSettings.user_profiles` |
| 16 | `group_whitelist` | `list` | `[]` | 字符串列表 | 同 `partner_ids` 清洗规则；为空表示不限群；支持匹配裸 `group_id` 或 `platform_id:group_id` |
| 17 | `group_blacklist` | `list` | `[]` | 字符串列表 | 同 `partner_ids` 清洗规则；支持匹配裸 `group_id` 或 `platform_id:group_id`；**优先级高于白名单** |
| 18 | `followup_enable` | `bool` | `false` | 布尔值 | 同 `enabled` 布尔规则；脏值回退 `False`（**默认关闭**，确保升级至 `v0.2.0` 零非预期行为变化） |
| 19 | `followup_scope` | `string`（附 `"options": ["partner_only", "all"]`） | `"partner_only"` | `"partner_only"` / `"all"` | 仅接受 `str` 并 `.strip()` 后校验白名单 `{"partner_only", "all"}`；非法值或非字符串回退 `"partner_only"` |
| 20 | `followup_window_seconds` | `int` | `60` | `[5, 600]` | 拒绝 `bool`；接受 `int` 或纯整数字符串；解析失败回退 `60`；超界裁剪至 `[5, 600]` |
| 21 | `followup_max_turns` | `int` | `5` | `[1, 20]` | 拒绝 `bool`；接受 `int` 或纯整数字符串；解析失败回退 `5`；超界裁剪至 `[1, 20]` |
| 22 | `followup_exclude_prefixes` | `list` | `[]` | 字符串列表 | 仅接受 `list`/`tuple`/`set`，过滤非 `str`、去首尾空白、忽略空项并保序去重；脏值回退 `()` |
| 23 | `followup_intent_gate_enable` | `bool` | `false` | 布尔值 | 同 `enabled` 布尔规则；脏值回退 `False`（仅在 `followup_enable=true` 时生效） |
| 24 | `followup_intent_provider_id` | `string`（附 `"_special": "select_provider"`） | `""` | 字符串（支持 AstrBot WebUI 下拉直选模型提供商） | 仅接受 `str` 并 `.strip()`；非字符串回退 `""`；**默认必须为空串 `""`**，文档与提示中占位符统一用 `<FAST_INTENT_PROVIDER_ID>` |
| 25 | `followup_intent_context_messages` | `int` | `5` | `[1, 12]` | 拒绝 `bool`；接受 `int` 或纯整数字符串；解析失败回退 `5`；超界裁剪至 `[1, 12]` |
| 26 | `followup_intent_timeout_seconds` | `float` | `3.0` | `[0.5, 15.0]` | **拒绝 `bool` 类型**；接受 `int`/`float` 或有限实数字符串；**拒绝 `NaN` 与 `±inf`**（须满足 `math.isfinite`）；解析失败回退 `3.0`；超界裁剪至 `[0.5, 15.0]` |
| 27 | `followup_intent_fallback_allow` | `bool` | `false` | 布尔值 | 同 `enabled` 布尔规则；脏值回退 `False`（仅当 Provider 缺失、超时或推理异常时生效，对 `intent_unparseable` 不触发） |

**默认提示词文案（冻结）**：
- `partner_hint` 默认值：`"当前发言者是你的亲密伴侣（并非普通群友）。即使在公开群聊中也要立刻认出对方，语气自然熟稔、适当偏袒护短。"`
- `member_hint` 默认值：`"当前发言者是普通群友，请保持公开群聊应有的分寸与距离，勿当作亲密伴侣对待。"`

> **Python 布尔子类与特殊浮点陷阱提示**：在 Python 中 `isinstance(True, int)` 为 `True`，且 `float("nan")` / `float("inf")` 会绕过常规数值比较。解析整型与浮点配置时，必须**先检查 `if isinstance(raw, bool): return default`**，浮点配置还必须通过 `math.isfinite(parsed)` 拒绝 `NaN` 与 `±inf`。

### 4.1 `user_profiles_json` 解析与降级规范
预期 JSON 格式（使用脱敏占位符展示，`_conf_schema.json` 的 `hint` 字段同样必须严格使用脱敏占位符）：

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

**容错降级规则（永不抛异常）**：
1. 支持输入为 `str`（经 `json.loads` 解析）或已预解析的 `Mapping`（兼容部分宿主直接传字典的场景）；若输入为空串、空白串或其它类型，直接返回空只读映射 `{}`。
2. 若 `json.loads` 抛出 `JSONDecodeError`，或解析结果根节点不是 `dict`，记录单条告警日志（不泄露原文敏感串）并返回空映射 `{}`，不中断配置解析。
3. 遍历根字典每个 `(raw_uid, raw_entry)`：
   - 若 `raw_uid` 非 `str` 或 `.strip()` 为空，跳过该条目；
   - 若 `raw_entry` 不是 `Mapping`，跳过该条目（不连坐影响其他合法条目）；
   - 提取 `alias = raw_entry.get("alias")`（仅当 `isinstance(..., str)` 时 `.strip()`，否则 `""`）与 `note = raw_entry.get("note")`（同上）；
   - 若 `alias == ""` 且 `note == ""`，跳过该条目；
   - 否则写入 `profiles[uid] = UserProfile(alias=alias, note=note)`。
4. 最终包装为 `MappingProxyType(profiles)`。

### 4.2 群白名单 / 黑名单匹配与 O(1) 早退规则
给定 `(settings, platform_id, group_id)`，记 `gid = group_id.strip()`：

1. **插件禁用 / 空群号 O(1) 早退**：若 `not settings.enabled` 或 `gid == ""` → 立即返回 `False`（跳过 `make_group_key` 拼接）。
2. **白/黑名单均空 O(1) 早退**：若 `not settings.group_blacklist_set and not settings.group_whitelist_set` → 立即返回 `True`（对全部群生效，跳过 `make_group_key` 字符串拼接）。
3. **仅在至少一个名单非空时**构造 `gkey = make_group_key(platform_id, gid)` 并通过 O(1) `frozenset` 索引判定：
   - **黑名单最高优先级**：若 `gid in settings.group_blacklist_set` 或 `gkey in settings.group_blacklist_set` → 返回 `False`（即便同时出现在白名单中亦禁用）。
   - **白名单判定**：
     - 若 `not settings.group_whitelist_set` → 返回 `True`（对全部非黑名单群生效）。
     - 否则当且仅当 `gid in settings.group_whitelist_set` 或 `gkey in settings.group_whitelist_set` → 返回 `True`，否则 `False`。

---

## 5. `metadata.yaml` 插件元信息契约

插件根目录 `metadata.yaml` 必须包含以下字段，且内容严格脱敏：

```yaml
name: astrbot_plugin_group_awareness
desc: 在开启群聊隔离对话（unique_session）的前提下，提供按真实群号共享的全群围观上下文、基于平台 User ID 的发送者身份强识别，以及可选的连续对话粘性窗口与轻量意图门禁免唤醒续聊
help: 在 WebUI 插件配置中填写 partner_ids 与可选的 user_profiles_json 即可热生效；如需群聊免 @ 连续追问，可按需开启 followup_enable 及可选的轻量意图门禁。无需关闭 unique_session，也不修改 AstrBot 核心配置。
version: v0.2.0
author: local
repo: ""
```

---

## 6. 强制脱敏规范

全仓库（含 `docs/`、`tasks/`、`templates/`、`_conf_schema.json`、`metadata.yaml`、源码与全部测试夹具）强制遵守以下脱敏红线：

1. **严禁出现任何真实或看似真实的敏感信息**：
   - 严禁出现真实 32 位十六进制 OpenID（连测试夹具中也禁止构造 32 位纯十六进制字符串，建议统一使用语义化测试 ID，如 `"test_partner_uid_1"`、`"test_known_uid_1"`、`"test_member_uid_1"`，文档中统一使用尖括号占位符）。
   - 严禁出现真实个人昵称、外号、人设名、真实群号、真实模型提供商 ID、真实服务器 IP、主机名、绝对部署路径或任何密钥/Token。
2. **标准占位符词汇表**（文档与模板全仓统一）：
   - 用户 ID：`<PARTNER_OPENID>`、`<KNOWN_USER_1_OPENID>`、`<KNOWN_USER_2_OPENID>`、`<MEMBER_OPENID>`
   - 用户称谓：`<PARTNER_NICKNAME>`、`<KNOWN_USER_1_NICKNAME>`、`<KNOWN_USER_1_ALIAS>`、`<KNOWN_USER_1_NOTE>`、`<KNOWN_USER_2_NICKNAME>`、`<KNOWN_USER_2_ALIAS>`、`<MEMBER_NICKNAME>`、`<BOT_DISPLAY_NAME>`
   - 群与平台：`<PLATFORM_ID>`、`<GROUP_ID>`、`<GROUP_ID_A>`、`<GROUP_ID_B>`
   - 模型提供商：`<FAST_INTENT_PROVIDER_ID>`
   - 环境与部署：`<ASTRBOT_PLUGINS_DIR>`、`<SERVER_HOST>`
3. **默认配置零预填**：`_conf_schema.json` 中 `partner_ids` 默认值必须为 `[]`，`user_profiles_json` 默认值必须为 `"{}"`，`bot_display_name` 默认值必须为通用中性名称 `"助手"`，`followup_enable` 与 `followup_intent_gate_enable` 默认值必须为 `false`，`followup_intent_provider_id` 默认值必须为 `""`。
