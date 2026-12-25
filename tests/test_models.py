"""Offline unit tests for Layer 1 ``core/models.py`` and ``core/ports.py``."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from types import MappingProxyType
from typing import Any, cast

import pytest

from core.models import (
    CONTRACT_VERSION,
    DEFAULT_MEMBER_HINT,
    DEFAULT_PARTNER_HINT,
    FollowupCandidateInput,
    FollowupDecision,
    FollowupScopeType,
    FollowupState,
    GroupRecord,
    IntentGateDecision,
    NormalizedMessage,
    PluginSettings,
    PromptBlocks,
    SenderIdentity,
    UserProfile,
    make_group_key,
)
from core.ports import FollowupTrackerPort, GroupBufferPort, IdentityLookupPort, TextPartLike


def test_contract_version_is_v1_2() -> None:
    """Contract version must be frozen at ``1.2``."""
    assert CONTRACT_VERSION == "1.2"
    assert isinstance(CONTRACT_VERSION, str)


def test_all_ten_core_dtos_use_slots_and_are_frozen() -> None:
    """All 10 DTOs must enforce ``slots=True`` (no ``__dict__``) and ``frozen=True``."""
    profile = UserProfile(alias="<KNOWN_USER_1_ALIAS>", note="<KNOWN_USER_1_NOTE>")
    identity = SenderIdentity(
        user_id="test_partner_uid_1",
        nickname="<PARTNER_NICKNAME>",
        role="partner",
    )
    record = GroupRecord(
        seq=1,
        timestamp="21:10:04",
        sender_id="test_member_uid_1",
        sender_tag="<MEMBER_NICKNAME>",
        is_bot=False,
        reply_to_tag="",
        content="hello group",
        umo="qq_official:GroupMessage:test_umo_1",
    )
    settings = PluginSettings(
        partner_ids=("test_partner_uid_1",),
        user_profiles={"test_known_uid_1": profile},
        followup_exclude_prefixes=("Bot:",),
    )
    normalized = NormalizedMessage(text="hello")
    blocks = PromptBlocks(identity_block="<system_reminder>id</system_reminder>")
    followup_state = FollowupState(last_bot_reply_ts=120.5, consecutive_turns=1)
    followup_candidate = FollowupCandidateInput(
        group_key="qq_official:<GROUP_ID_A>",
        sender_id="test_partner_uid_1",
        sender_role="partner",
        plain_text="再帮我查一下",
        normalized_text="再帮我查一下",
    )
    followup_decision = FollowupDecision(
        allowed=True,
        reason="passed",
        needs_intent_gate=True,
        remaining_seconds=45.0,
        consecutive_turns=1,
    )
    intent_decision = IntentGateDecision(
        allowed=True,
        reason="intent_yes",
        raw_answer="YES",
        used_fallback=False,
    )

    dto_mutations: tuple[tuple[object, str, object], ...] = (
        (profile, "alias", "mutated"),
        (identity, "role", "member"),
        (record, "content", "mutated"),
        (record, "rendered_line", "mutated"),
        (settings, "enabled", False),
        (settings, "partner_id_set", frozenset[str]()),
        (settings, "followup_enable", True),
        (settings, "followup_exclude_prefixes_lower", ()),
        (normalized, "text", "mutated"),
        (blocks, "identity_block", None),
        (followup_state, "consecutive_turns", 99),
        (followup_candidate, "plain_text", "mutated"),
        (followup_decision, "allowed", False),
        (intent_decision, "allowed", False),
    )

    for obj, attr, value in dto_mutations:
        assert hasattr(type(obj), "__slots__"), f"{type(obj).__name__} must define __slots__"
        assert not hasattr(obj, "__dict__"), f"{type(obj).__name__} must use slots=True"
        with pytest.raises(FrozenInstanceError):
            setattr(obj, attr, value)

    assert isinstance(settings.user_profiles, MappingProxyType)
    with pytest.raises(TypeError):
        cast(Any, settings.user_profiles)["test_member_uid_1"] = UserProfile(alias="x")


def test_group_record_precomputed_rendered_line_and_equality() -> None:
    """``GroupRecord.rendered_line`` must pre-render accurately and stay outside repr/equality."""
    member_rec = GroupRecord(
        seq=10,
        timestamp="21:10:04",
        sender_id="test_member_uid_1",
        sender_tag="<MEMBER_NICKNAME>",
        is_bot=False,
        reply_to_tag="",
        content="晚上吃啥",
        umo="umo_member_1",
    )
    assert member_rec.rendered_line == "[21:10:04] <MEMBER_NICKNAME>: 晚上吃啥"
    assert "rendered_line" not in repr(member_rec)

    member_rec_dup = GroupRecord(
        seq=10,
        timestamp="21:10:04",
        sender_id="test_member_uid_1",
        sender_tag="<MEMBER_NICKNAME>",
        is_bot=False,
        reply_to_tag="",
        content="晚上吃啥",
        umo="umo_member_1",
    )
    assert member_rec == member_rec_dup

    bot_rec_with_target = GroupRecord(
        seq=11,
        timestamp="21:10:09",
        sender_id="__bot__",
        sender_tag="助手",
        is_bot=True,
        reply_to_tag="<PARTNER_NICKNAME>(伴侣)",
        content="去吃火锅吧",
        umo="umo_partner_1",
    )
    assert (
        bot_rec_with_target.rendered_line
        == "[21:10:09] 助手(你) -> <PARTNER_NICKNAME>(伴侣): 去吃火锅吧"
    )
    assert "rendered_line" not in repr(bot_rec_with_target)

    bot_rec_no_target = GroupRecord(
        seq=12,
        timestamp="21:10:15",
        sender_id="__bot__",
        sender_tag="助手",
        is_bot=True,
        reply_to_tag="",
        content="大家好",
        umo="umo_group_1",
    )
    assert bot_rec_no_target.rendered_line == "[21:10:15] 助手(你): 大家好"


def test_plugin_settings_derived_frozensets_and_sanitized_defaults() -> None:
    """``PluginSettings`` must provide O(1) derived indexes and sanitized v1.2 defaults."""
    defaults = PluginSettings()
    assert defaults.enabled is True
    assert defaults.buffer_max_size == 80
    assert defaults.max_inject_messages == 25
    assert defaults.initial_inject_messages == 15
    assert defaults.max_chars_per_message == 160
    assert defaults.record_bot_replies is True
    assert defaults.bot_display_name == "助手"
    assert defaults.strip_builtin_group_context is True
    assert defaults.inject_identity_reminder is True
    assert defaults.inject_identity_in_private is True
    assert defaults.partner_ids == ()
    assert defaults.partner_label == "亲密伴侣"
    assert defaults.partner_hint == DEFAULT_PARTNER_HINT
    assert defaults.member_hint == DEFAULT_MEMBER_HINT
    assert isinstance(defaults.user_profiles, MappingProxyType)
    assert len(defaults.user_profiles) == 0
    assert defaults.group_whitelist == ()
    assert defaults.group_blacklist == ()
    assert defaults.followup_enable is False
    assert defaults.followup_scope == "partner_only"
    assert defaults.followup_window_seconds == 60
    assert defaults.followup_max_turns == 5
    assert defaults.followup_exclude_prefixes == ()
    assert defaults.followup_intent_gate_enable is False
    assert defaults.followup_intent_provider_id == ""
    assert defaults.followup_intent_context_messages == 5
    assert defaults.followup_intent_timeout_seconds == 3.0
    assert defaults.followup_intent_fallback_allow is False
    assert defaults.partner_id_set == frozenset()
    assert defaults.group_whitelist_set == frozenset()
    assert defaults.group_blacklist_set == frozenset()
    assert defaults.followup_exclude_prefixes_lower == ()

    scope_all: FollowupScopeType = "all"
    custom = PluginSettings(
        partner_ids=("test_partner_uid_1", "test_partner_uid_2"),
        group_whitelist=("<GROUP_ID_A>", "qq_official:<GROUP_ID_B>"),
        group_blacklist=("<GROUP_ID_B>",),
        followup_enable=True,
        followup_scope=scope_all,
        followup_window_seconds=90,
        followup_max_turns=8,
        followup_exclude_prefixes=("Bot:", "CMD_", "测试Prefix"),
        followup_intent_gate_enable=True,
        followup_intent_provider_id="<FAST_INTENT_PROVIDER_ID>",
        followup_intent_context_messages=6,
        followup_intent_timeout_seconds=4.5,
        followup_intent_fallback_allow=True,
    )
    assert isinstance(custom.partner_id_set, frozenset)
    assert isinstance(custom.group_whitelist_set, frozenset)
    assert isinstance(custom.group_blacklist_set, frozenset)
    assert custom.partner_id_set == frozenset({"test_partner_uid_1", "test_partner_uid_2"})
    assert custom.group_whitelist_set == frozenset({"<GROUP_ID_A>", "qq_official:<GROUP_ID_B>"})
    assert custom.group_blacklist_set == frozenset({"<GROUP_ID_B>"})
    assert custom.followup_exclude_prefixes_lower == ("bot:", "cmd_", "测试prefix")

    custom_repr = repr(custom)
    assert "partner_id_set" not in custom_repr
    assert "group_whitelist_set" not in custom_repr
    assert "group_blacklist_set" not in custom_repr
    assert "followup_exclude_prefixes_lower" not in custom_repr
    assert custom == PluginSettings(
        partner_ids=("test_partner_uid_1", "test_partner_uid_2"),
        group_whitelist=("<GROUP_ID_A>", "qq_official:<GROUP_ID_B>"),
        group_blacklist=("<GROUP_ID_B>",),
        followup_enable=True,
        followup_scope="all",
        followup_window_seconds=90,
        followup_max_turns=8,
        followup_exclude_prefixes=("Bot:", "CMD_", "测试Prefix"),
        followup_intent_gate_enable=True,
        followup_intent_provider_id="<FAST_INTENT_PROVIDER_ID>",
        followup_intent_context_messages=6,
        followup_intent_timeout_seconds=4.5,
        followup_intent_fallback_allow=True,
    )


def test_v1_2_followup_and_intent_gate_dto_defaults() -> None:
    """All 4 new v1.2 DTOs must expose contract-exact field names and default values."""
    state = FollowupState(last_bot_reply_ts=12.5)
    assert state.last_bot_reply_ts == 12.5
    assert state.consecutive_turns == 0

    candidate = FollowupCandidateInput(
        group_key="qq_official:<GROUP_ID_A>",
        sender_id="test_member_uid_1",
        sender_role="member",
        plain_text="刚才那个方案呢",
        normalized_text="刚才那个方案呢",
    )
    assert candidate.has_image is False
    assert candidate.is_at_or_wake is False
    assert candidate.is_command is False
    assert candidate.mentions_other is False
    assert candidate.mentions_all is False
    assert candidate.reply_to_other is False
    assert candidate.bot_self_id == ""

    decision = FollowupDecision(allowed=False, reason="disabled")
    assert decision.allowed is False
    assert decision.reason == "disabled"
    assert decision.needs_intent_gate is False
    assert decision.remaining_seconds == 0.0
    assert decision.consecutive_turns == 0

    intent = IntentGateDecision(allowed=False, reason="intent_no")
    assert intent.allowed is False
    assert intent.reason == "intent_no"
    assert intent.raw_answer == ""
    assert intent.used_fallback is False


def test_sender_identity_display_tag_all_branches() -> None:
    """``SenderIdentity.display_tag`` must follow exact priority and fallback rules."""
    partner = SenderIdentity(
        user_id="test_partner_uid_1",
        nickname="<PARTNER_NICKNAME>",
        role="partner",
        alias="ignored_alias",
        note="ignored_note",
    )
    assert partner.display_tag == "<PARTNER_NICKNAME>(伴侣)"

    known_with_alias = SenderIdentity(
        user_id="test_known_uid_1",
        nickname="<KNOWN_USER_1_NICKNAME>",
        role="known",
        alias="<KNOWN_USER_1_ALIAS>",
        note="<KNOWN_USER_1_NOTE>",
    )
    assert known_with_alias.display_tag == "<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>)"

    known_note_only = SenderIdentity(
        user_id="test_known_uid_2",
        nickname="<KNOWN_USER_2_NICKNAME>",
        role="known",
        alias="",
        note="群内熟人",
    )
    assert known_note_only.display_tag == "<KNOWN_USER_2_NICKNAME>"

    known_blank_alias = SenderIdentity(
        user_id="test_known_uid_2",
        nickname="<KNOWN_USER_2_NICKNAME>",
        role="known",
        alias="   ",
        note="群内熟人",
    )
    assert known_blank_alias.display_tag == "<KNOWN_USER_2_NICKNAME>"

    member = SenderIdentity(
        user_id="test_member_uid_1",
        nickname=" <MEMBER_NICKNAME> ",
        role="member",
    )
    assert member.display_tag == "<MEMBER_NICKNAME>"

    bot = SenderIdentity(
        user_id="__bot__",
        nickname="助手",
        role="bot",
    )
    assert bot.display_tag == "助手"

    blank_nick_fallback_uid = SenderIdentity(
        user_id="test_member_uid_1",
        nickname="   ",
        role="member",
    )
    assert blank_nick_fallback_uid.display_tag == "test_mem"

    blank_nick_partner_short_uid = SenderIdentity(
        user_id="u123",
        nickname="",
        role="partner",
    )
    assert blank_nick_partner_short_uid.display_tag == "u123(伴侣)"

    all_blank_unknown = SenderIdentity(
        user_id="   ",
        nickname="  ",
        role="member",
    )
    assert all_blank_unknown.display_tag == "unknown"

    all_blank_partner = SenderIdentity(
        user_id="",
        nickname="",
        role="partner",
    )
    assert all_blank_partner.display_tag == "unknown(伴侣)"


def test_make_group_key_normalization_and_validation() -> None:
    """``make_group_key`` must trim inputs, default empty platform, and reject empty group_id."""
    assert make_group_key("qq_official", "<GROUP_ID_A>") == "qq_official:<GROUP_ID_A>"
    assert make_group_key(" qq_official ", " <GROUP_ID_A> ") == "qq_official:<GROUP_ID_A>"
    assert make_group_key("", "<GROUP_ID_A>") == "default:<GROUP_ID_A>"
    assert make_group_key("   ", " <GROUP_ID_B> ") == "default:<GROUP_ID_B>"

    with pytest.raises(ValueError, match="group_id"):
        make_group_key("qq_official", "")

    with pytest.raises(ValueError, match="group_id"):
        make_group_key("qq_official", "   ")


def test_normalized_message_should_record_rules() -> None:
    """``NormalizedMessage.should_record`` must filter commands and blank messages."""
    assert NormalizedMessage(text="hello").should_record is True
    assert NormalizedMessage(text="[图片]", has_media=True).should_record is True
    assert NormalizedMessage(text="  hi  ").should_record is True
    assert NormalizedMessage(text="").should_record is False
    assert NormalizedMessage(text="   \t ").should_record is False
    assert NormalizedMessage(text="/help", is_command=True).should_record is False
    assert (
        NormalizedMessage(text="/reset", is_command=True, is_reset_command=True).should_record
        is False
    )
    assert NormalizedMessage(text="/new", is_reset_command=True).should_record is False


def test_prompt_blocks_injection_texts_ordering() -> None:
    """``PromptBlocks.injection_texts`` must preserve identity-first order with exact tuples."""
    both = PromptBlocks(
        identity_block="<system_reminder>identity</system_reminder>",
        group_context_block="<system_reminder>context</system_reminder>",
        strip_builtin_indices=(0, 2),
    )
    assert both.injection_texts == (
        "<system_reminder>identity</system_reminder>",
        "<system_reminder>context</system_reminder>",
    )

    id_only = PromptBlocks(identity_block="<system_reminder>identity</system_reminder>")
    assert id_only.injection_texts == ("<system_reminder>identity</system_reminder>",)

    ctx_only = PromptBlocks(group_context_block="<system_reminder>context</system_reminder>")
    assert ctx_only.injection_texts == ("<system_reminder>context</system_reminder>",)

    empty = PromptBlocks()
    assert empty.injection_texts == ()

    blank_strings = PromptBlocks(identity_block="", group_context_block="")
    assert blank_strings.injection_texts == ()


class _StubIdentityLookup:
    def resolve(self, user_id: str, nickname: str = "") -> SenderIdentity:
        return SenderIdentity(user_id=user_id, nickname=nickname, role="member")

    def lookup_display_tag(self, user_id: str, fallback_name: str = "") -> str:
        return self.resolve(user_id, fallback_name).display_tag


class _StubGroupBuffer:
    def append_user_message(
        self,
        group_key: str,
        sender_id: str,
        sender_tag: str,
        content: str,
        umo: str,
        timestamp: str | None = None,
    ) -> int:
        _ = (group_key, sender_id, sender_tag, content, umo, timestamp)
        return 1

    def append_bot_reply(
        self,
        group_key: str,
        umo: str,
        bot_name: str,
        reply_to_tag: str,
        content: str,
        timestamp: str | None = None,
    ) -> int:
        _ = (group_key, umo, bot_name, reply_to_tag, content, timestamp)
        return 2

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
        _ = (group_key, umo, exclude_seq, is_fresh_session, max_inject, initial_inject)
        return []

    def reset_cursor(self, group_key: str, umo: str) -> None:
        _ = (group_key, umo)

    def resize(self, new_max_size: int) -> None:
        _ = new_max_size

    def peek_recent(self, group_key: str, limit: int = 5) -> list[GroupRecord]:
        _ = (group_key, limit)
        return []


class _StubFollowupTracker:
    def get_state(self, group_key: str, sender_id: str) -> FollowupState | None:
        _ = (group_key, sender_id)
        return FollowupState(last_bot_reply_ts=10.0, consecutive_turns=0)

    def mark_bot_replied(
        self,
        group_key: str,
        sender_id: str,
        *,
        is_followup: bool,
    ) -> FollowupState:
        _ = (group_key, sender_id)
        return FollowupState(last_bot_reply_ts=20.0, consecutive_turns=1 if is_followup else 0)

    def clear_user(self, group_key: str, sender_id: str) -> None:
        _ = (group_key, sender_id)

    def clear_group(self, group_key: str) -> None:
        _ = group_key

    def now(self) -> float:
        return 25.0


class _StubTextPart:
    def __init__(self, text: str) -> None:
        self._text = text

    @property
    def text(self) -> str:
        return self._text


def _use_identity_port(port: IdentityLookupPort) -> str:
    return port.lookup_display_tag("test_member_uid_1", "<MEMBER_NICKNAME>")


def _use_buffer_port(port: GroupBufferPort) -> list[GroupRecord]:
    seq = port.append_user_message(
        "qq_official:<GROUP_ID_A>",
        "test_member_uid_1",
        "<MEMBER_NICKNAME>",
        "hi",
        "umo_1",
    )
    port.append_bot_reply("qq_official:<GROUP_ID_A>", "umo_1", "助手", "<MEMBER_NICKNAME>", "ok")
    port.reset_cursor("qq_official:<GROUP_ID_A>", "umo_1")
    port.resize(100)
    _ = port.peek_recent("qq_official:<GROUP_ID_A>", limit=5)
    return port.fetch_delta("qq_official:<GROUP_ID_A>", "umo_1", exclude_seq=seq)


def _use_followup_tracker_port(port: FollowupTrackerPort) -> FollowupState | None:
    _ = port.now()
    state = port.mark_bot_replied(
        "qq_official:<GROUP_ID_A>", "test_partner_uid_1", is_followup=True
    )
    port.clear_user("qq_official:<GROUP_ID_A>", "test_partner_uid_1")
    port.clear_group("qq_official:<GROUP_ID_A>")
    return port.get_state("qq_official:<GROUP_ID_A>", "test_partner_uid_1") or state


def _use_text_part_like(part: TextPartLike) -> str:
    return part.text


def test_ports_static_compatibility_and_not_runtime_checkable() -> None:
    """All ports must satisfy static typing and must NOT use ``@runtime_checkable``."""
    lookup = _StubIdentityLookup()
    buffer = _StubGroupBuffer()
    tracker = _StubFollowupTracker()
    part = _StubTextPart("hello")

    assert _use_identity_port(lookup) == "<MEMBER_NICKNAME>"
    assert _use_buffer_port(buffer) == []
    assert _use_followup_tracker_port(tracker) == FollowupState(
        last_bot_reply_ts=10.0,
        consecutive_turns=0,
    )
    assert _use_text_part_like(part) == "hello"

    for protocol_cls, sample in (
        (TextPartLike, part),
        (IdentityLookupPort, lookup),
        (GroupBufferPort, buffer),
        (FollowupTrackerPort, tracker),
    ):
        with pytest.raises(TypeError):
            isinstance(sample, cast(Any, protocol_cls))
