"""Core immutable domain data models and contract constants (Layer 1).

Strictly zero third-party and zero host (``astrbot``) dependencies: uses Python
3.11+ standard library only.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal, TypeAlias

CONTRACT_VERSION: Final[str] = "1.2"

RoleType: TypeAlias = Literal["partner", "known", "member", "bot"]
FollowupScopeType: TypeAlias = Literal["partner_only", "all"]

DEFAULT_PARTNER_HINT: Final[str] = (
    "当前发言者是你的亲密伴侣（并非普通群友）。"
    "即使在公开群聊中也要立刻认出对方，语气自然熟稔、适当偏袒护短。"
)
DEFAULT_MEMBER_HINT: Final[str] = (
    "当前发言者是普通群友，请保持公开群聊应有的分寸与距离，勿当作亲密伴侣对待。"
)

_EMPTY_USER_PROFILES: Final[Mapping[str, UserProfile]] = MappingProxyType({})


def _empty_user_profiles() -> Mapping[str, UserProfile]:
    """Return the shared read-only empty user profiles mapping."""
    return _EMPTY_USER_PROFILES


@dataclass(frozen=True, slots=True)
class UserProfile:
    """Remarked group member profile parsed from ``user_profiles_json``."""

    alias: str = ""
    note: str = ""


@dataclass(frozen=True, slots=True)
class SenderIdentity:
    """Resolved sender identity DTO produced strictly from real ``user_id``."""

    user_id: str
    nickname: str
    role: RoleType
    alias: str = ""
    note: str = ""

    @property
    def display_tag(self) -> str:
        """Build the compact display tag used in shared group chat logs."""
        uid = self.user_id.strip()
        base = self.nickname.strip() or (uid[:8] if uid else "unknown")
        if self.role == "partner":
            return f"{base}(伴侣)"
        if self.role == "known":
            alias = self.alias.strip()
            if alias:
                return f"{base}({alias})"
        return base


@dataclass(frozen=True, slots=True)
class GroupRecord:
    """Single read-only record stored in the shared group ring buffer."""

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


@dataclass(frozen=True, slots=True)
class PluginSettings:
    """Immutable strongly typed snapshot of the 27 frozen plugin config keys."""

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
    partner_hint: str = DEFAULT_PARTNER_HINT
    member_hint: str = DEFAULT_MEMBER_HINT
    user_profiles: Mapping[str, UserProfile] = field(default_factory=_empty_user_profiles)
    group_whitelist: tuple[str, ...] = ()
    group_blacklist: tuple[str, ...] = ()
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
    partner_id_set: frozenset[str] = field(init=False, repr=False, compare=False)
    group_whitelist_set: frozenset[str] = field(init=False, repr=False, compare=False)
    group_blacklist_set: frozenset[str] = field(init=False, repr=False, compare=False)
    followup_exclude_prefixes_lower: tuple[str, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.user_profiles, MappingProxyType):
            object.__setattr__(
                self,
                "user_profiles",
                MappingProxyType(dict(self.user_profiles)),
            )
        object.__setattr__(self, "partner_id_set", frozenset(self.partner_ids))
        object.__setattr__(self, "group_whitelist_set", frozenset(self.group_whitelist))
        object.__setattr__(self, "group_blacklist_set", frozenset(self.group_blacklist))
        object.__setattr__(
            self,
            "followup_exclude_prefixes_lower",
            tuple(prefix.lower() for prefix in self.followup_exclude_prefixes),
        )


@dataclass(frozen=True, slots=True)
class NormalizedMessage:
    """Immutable output of message component normalization and filtering."""

    text: str
    is_command: bool = False
    is_reset_command: bool = False
    truncated: bool = False
    has_media: bool = False

    @property
    def should_record(self) -> bool:
        """Return True iff the message is non-command and contains non-blank text."""
        if self.is_command or self.is_reset_command or not self.text:
            return False
        return not self.text.isspace()


@dataclass(frozen=True, slots=True)
class PromptBlocks:
    """Prompt injection blocks and built-in context strip indices."""

    identity_block: str | None = None
    group_context_block: str | None = None
    strip_builtin_indices: tuple[int, ...] = ()

    @property
    def injection_texts(self) -> tuple[str, ...]:
        """Return 0/1/2 injection strings in deterministic order without list allocation."""
        if self.identity_block and self.group_context_block:
            return (self.identity_block, self.group_context_block)
        if self.identity_block:
            return (self.identity_block,)
        if self.group_context_block:
            return (self.group_context_block,)
        return ()


@dataclass(frozen=True, slots=True)
class FollowupState:
    """Per-(group, user) active follow-up sticky window state."""

    last_bot_reply_ts: float
    consecutive_turns: int = 0


@dataclass(frozen=True, slots=True)
class FollowupCandidateInput:
    """Host-extracted candidate message signals for Stage-1 hard-rule evaluation."""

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


@dataclass(frozen=True, slots=True)
class FollowupDecision:
    """Stage-1 hard-rule follow-up evaluation decision DTO."""

    allowed: bool
    reason: str
    needs_intent_gate: bool = False
    remaining_seconds: float = 0.0
    consecutive_turns: int = 0


@dataclass(frozen=True, slots=True)
class IntentGateDecision:
    """Stage-2 lightweight LLM intent gate decision DTO."""

    allowed: bool
    reason: str
    raw_answer: str = ""
    used_fallback: bool = False


def make_group_key(platform_id: str, group_id: str) -> str:
    """Build the normalized multi-group isolation key ``<platform_id>:<group_id>``.

    Raises:
        ValueError: If ``group_id`` is empty or whitespace-only.
    """
    gid = group_id.strip()
    if not gid:
        raise ValueError("group_id must not be empty")
    pid = platform_id.strip() or "default"
    return f"{pid}:{gid}"


__all__ = (
    "CONTRACT_VERSION",
    "DEFAULT_MEMBER_HINT",
    "DEFAULT_PARTNER_HINT",
    "FollowupCandidateInput",
    "FollowupDecision",
    "FollowupScopeType",
    "FollowupState",
    "GroupRecord",
    "IntentGateDecision",
    "NormalizedMessage",
    "PluginSettings",
    "PromptBlocks",
    "RoleType",
    "SenderIdentity",
    "UserProfile",
    "make_group_key",
)
