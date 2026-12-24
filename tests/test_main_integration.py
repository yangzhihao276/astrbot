"""Pure offline end-to-end simulation tests for ``main.py`` (Wave 3 / T3.2).

Injects lightweight fake ``astrbot.*`` modules into ``sys.modules`` via
``monkeypatch`` (fully restored on teardown), imports and instantiates the real
``GroupAwarenessPlugin`` from ``main.py``, and drives all three async hooks with
``asyncio.run`` across all required multi-user, multi-group, reset, stripping,
private-chat, hot-reload, and fault-isolation scenarios.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol, TypeVar, cast

import pytest

import core.config as core_config_module
from core.buffer import GroupRingBuffer

_F = TypeVar("_F", bound=Callable[..., Any])


# ==============================================================================
# Lightweight Offline AstrBot v4.30.5 Stubs
# ==============================================================================


class FakeEventMessageType(Enum):
    """Minimal stand-in for ``astrbot.api.event.filter.EventMessageType``."""

    GROUP_MESSAGE = "GroupMessage"
    PRIVATE_MESSAGE = "PrivateMessage"
    ALL = "All"


class FakeMessageType(Enum):
    """Minimal stand-in for ``astrbot.core.platform.message_type.MessageType``."""

    GROUP_MESSAGE = "GroupMessage"
    FRIEND_MESSAGE = "FriendMessage"
    OTHER_MESSAGE = "OtherMessage"


class FakeAstrBotConfig(dict[str, Any]):
    """Minimal dict-subclass stand-in for ``astrbot.api.AstrBotConfig``."""


class FakeContext:
    """Minimal stand-in for ``astrbot.api.star.Context``."""


class FakeStar:
    """Minimal stand-in for ``astrbot.api.star.Star``."""

    def __init__(self, context: FakeContext) -> None:
        self.context: FakeContext = context


@dataclass
class FakeTextPart:
    """Minimal stand-in for ``astrbot.core.agent.message.TextPart``."""

    text: str


@dataclass
class FakeProviderRequest:
    """Minimal stand-in for ``astrbot.api.provider.ProviderRequest``."""

    contexts: list[dict[str, str]] | None = field(default_factory=lambda: [])
    extra_user_content_parts: list[object] | None = field(default_factory=lambda: [])


@dataclass
class FakeMessageEventResult:
    """Minimal stand-in for AstrBot ``MessageEventResult``."""

    chain: list[object] = field(default_factory=lambda: [])
    plain_text: str = ""

    def get_plain_text(self) -> str:
        return self.plain_text


# 9 fake message components + 1 unknown component (exact AstrBot class names)


@dataclass
class Plain:
    text: str


@dataclass
class At:
    qq: str | int = ""
    name: str = ""


class AtAll:
    pass


@dataclass
class Reply:
    message_str: str = ""
    chain: list[object] = field(default_factory=lambda: [])
    text: str = ""


class Image:
    pass


class Face:
    pass


class Record:
    pass


class Video:
    pass


class File:
    pass


class UnknownComponent:
    """Non-text control/metadata component that must be skipped safely."""


class FakeAstrMessageEvent:
    """Minimal stand-in for ``astrbot.api.event.AstrMessageEvent``."""

    def __init__(
        self,
        *,
        platform_id: str = "<PLATFORM_ID>",
        group_id: str = "<GROUP_ID_A>",
        sender_id: str = "test_member_uid_1",
        sender_name: str = "<MEMBER_NICKNAME>",
        bot_self_id: str = "test_bot_uid_1",
        message_type: FakeMessageType = FakeMessageType.GROUP_MESSAGE,
        messages: list[object] | None = None,
        message_str: str = "",
        unified_msg_origin: str | None = None,
        result: FakeMessageEventResult | None = None,
        extra: dict[str, object] | None = None,
    ) -> None:
        self._platform_id = platform_id
        self._group_id = group_id
        self._sender_id = sender_id
        self._sender_name = sender_name
        self._bot_self_id = bot_self_id
        self._message_type = message_type
        self._messages: list[object] = list(messages) if messages is not None else []
        self.message_str = message_str
        if unified_msg_origin is not None:
            self.unified_msg_origin = unified_msg_origin
        elif message_type == FakeMessageType.GROUP_MESSAGE and group_id:
            # Simulate AstrBot unique_session=true isolated UMO (<sender_id>_<group_id>)
            self.unified_msg_origin = f"{platform_id}:GroupMessage:{sender_id}_{group_id}"
        else:
            self.unified_msg_origin = f"{platform_id}:FriendMessage:{sender_id}"
        self._result = result
        self._extra: dict[str, object] = dict(extra) if extra is not None else {}
        self.stop_event_calls: int = 0

    def get_platform_id(self) -> str:
        return self._platform_id

    def get_group_id(self) -> str:
        return self._group_id

    def get_sender_id(self) -> str:
        return self._sender_id

    def get_sender_name(self) -> str:
        return self._sender_name

    def get_self_id(self) -> str:
        return self._bot_self_id

    def get_message_type(self) -> FakeMessageType:
        return self._message_type

    def get_messages(self) -> list[object]:
        return self._messages

    def get_result(self) -> FakeMessageEventResult | None:
        return self._result

    def set_result(self, result: FakeMessageEventResult | None) -> None:
        self._result = result

    def get_extra(self, key: str, default: object = None) -> object:
        return self._extra.get(key, default)

    def set_extra(self, key: str, value: object) -> None:
        self._extra[key] = value

    def stop_event(self) -> None:
        self.stop_event_calls += 1


class FakeLogger:
    """Captures ``exception()`` calls for fault-isolation assertions."""

    def __init__(self) -> None:
        self.exception_messages: list[str] = []
        self._delegate = logging.getLogger("tests.fake_astrbot")

    def exception(self, msg: str, *args: object) -> None:
        formatted = msg % args if args else msg
        self.exception_messages.append(formatted)
        self._delegate.debug("Captured hook exception log: %s", formatted)

    def warning(self, msg: str, *args: object) -> None:
        self._delegate.debug(msg, *args)

    def info(self, msg: str, *args: object) -> None:
        self._delegate.debug(msg, *args)


class _PluginProtocol(Protocol):
    """Typed view of ``main.GroupAwarenessPlugin`` for strict pyright in tests."""

    config: dict[str, Any]

    async def on_group_message(self, event: FakeAstrMessageEvent) -> None: ...

    async def on_llm_request(
        self,
        event: FakeAstrMessageEvent,
        req: FakeProviderRequest,
    ) -> None: ...

    async def on_after_message_sent(self, event: FakeAstrMessageEvent) -> None: ...


def _get_plugin_buffer(plugin: _PluginProtocol) -> GroupRingBuffer:
    """Inspect the plugin's internal ring buffer in white-box E2E assertions."""
    return cast(GroupRingBuffer, vars(plugin)["_buffer"])


def _get_plugin_runtime(plugin: _PluginProtocol) -> object:
    """Inspect the plugin's cached compiled runtime object identity."""
    return vars(plugin)["_runtime"]


class _PluginFactoryProtocol(Protocol):
    def __call__(
        self,
        context: FakeContext,
        config: dict[str, Any] | None = None,
    ) -> _PluginProtocol: ...


@dataclass
class E2EHarness:
    """Offline test harness holding freshly imported ``main``, hook metadata, and stub logger."""

    main_module: ModuleType
    plugin_cls: _PluginFactoryProtocol
    logger: FakeLogger
    hook_registry: dict[str, dict[str, object]]

    def create_plugin(self, config: dict[str, Any] | None = None) -> _PluginProtocol:
        return self.plugin_cls(FakeContext(), config)


def _make_filter_module(
    hook_registry: dict[str, dict[str, object]],
) -> ModuleType:
    """Create a fake ``astrbot.api.event.filter`` module recording hook metadata."""
    filter_mod = ModuleType("astrbot.api.event.filter")

    def event_message_type(msg_type: FakeEventMessageType) -> Callable[[_F], _F]:
        def decorator(fn: _F) -> _F:
            hook_registry[fn.__name__] = {
                "kind": "event_message_type",
                "message_type": msg_type,
            }
            return fn

        return decorator

    def on_llm_request(*, priority: int = 0) -> Callable[[_F], _F]:
        def decorator(fn: _F) -> _F:
            hook_registry[fn.__name__] = {
                "kind": "on_llm_request",
                "priority": priority,
            }
            return fn

        return decorator

    def after_message_sent(*, priority: int = 0) -> Callable[[_F], _F]:
        def decorator(fn: _F) -> _F:
            hook_registry[fn.__name__] = {
                "kind": "after_message_sent",
                "priority": priority,
            }
            return fn

        return decorator

    filter_mod.__dict__.update(
        {
            "EventMessageType": FakeEventMessageType,
            "event_message_type": event_message_type,
            "on_llm_request": on_llm_request,
            "after_message_sent": after_message_sent,
        }
    )
    return filter_mod


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> Iterator[E2EHarness]:
    """Install isolated offline ``astrbot.*`` stubs and import ``main`` cleanly."""
    fake_logger = FakeLogger()
    hook_registry: dict[str, dict[str, object]] = {}

    astrbot_pkg = ModuleType("astrbot")
    astrbot_api = ModuleType("astrbot.api")
    astrbot_api_event = ModuleType("astrbot.api.event")
    astrbot_api_filter = _make_filter_module(hook_registry)
    astrbot_api_provider = ModuleType("astrbot.api.provider")
    astrbot_api_star = ModuleType("astrbot.api.star")
    astrbot_core = ModuleType("astrbot.core")
    astrbot_core_agent = ModuleType("astrbot.core.agent")
    astrbot_core_agent_msg = ModuleType("astrbot.core.agent.message")
    astrbot_core_platform = ModuleType("astrbot.core.platform")
    astrbot_core_platform_mt = ModuleType("astrbot.core.platform.message_type")

    astrbot_api.__dict__.update(
        {
            "AstrBotConfig": FakeAstrBotConfig,
            "logger": fake_logger,
            "event": astrbot_api_event,
            "provider": astrbot_api_provider,
            "star": astrbot_api_star,
        }
    )
    astrbot_api_event.__dict__.update(
        {
            "AstrMessageEvent": FakeAstrMessageEvent,
            "filter": astrbot_api_filter,
        }
    )
    astrbot_api_provider.__dict__["ProviderRequest"] = FakeProviderRequest
    astrbot_api_star.__dict__.update({"Context": FakeContext, "Star": FakeStar})
    astrbot_core_agent_msg.__dict__["TextPart"] = FakeTextPart
    astrbot_core_platform_mt.__dict__["MessageType"] = FakeMessageType

    astrbot_pkg.__dict__.update({"api": astrbot_api, "core": astrbot_core})
    astrbot_core.__dict__.update({"agent": astrbot_core_agent, "platform": astrbot_core_platform})
    astrbot_core_agent.__dict__["message"] = astrbot_core_agent_msg
    astrbot_core_platform.__dict__["message_type"] = astrbot_core_platform_mt

    stub_modules: dict[str, ModuleType] = {
        "astrbot": astrbot_pkg,
        "astrbot.api": astrbot_api,
        "astrbot.api.event": astrbot_api_event,
        "astrbot.api.event.filter": astrbot_api_filter,
        "astrbot.api.provider": astrbot_api_provider,
        "astrbot.api.star": astrbot_api_star,
        "astrbot.core": astrbot_core,
        "astrbot.core.agent": astrbot_core_agent,
        "astrbot.core.agent.message": astrbot_core_agent_msg,
        "astrbot.core.platform": astrbot_core_platform,
        "astrbot.core.platform.message_type": astrbot_core_platform_mt,
    }
    for name, mod in stub_modules.items():
        monkeypatch.setitem(sys.modules, name, mod)

    prev_main = sys.modules.pop("main", None)
    try:
        main_mod = importlib.import_module("main")
        plugin_cls = cast(_PluginFactoryProtocol, main_mod.__dict__["GroupAwarenessPlugin"])
        yield E2EHarness(
            main_module=main_mod,
            plugin_cls=plugin_cls,
            logger=fake_logger,
            hook_registry=hook_registry,
        )
    finally:
        sys.modules.pop("main", None)
        if prev_main is not None:
            sys.modules["main"] = prev_main


def _base_config(**overrides: object) -> FakeAstrBotConfig:
    """Build a standard sanitized plugin config dictionary."""
    cfg = FakeAstrBotConfig(
        {
            "enabled": True,
            "buffer_max_size": 80,
            "max_inject_messages": 25,
            "initial_inject_messages": 15,
            "max_chars_per_message": 160,
            "record_bot_replies": True,
            "bot_display_name": "<BOT_DISPLAY_NAME>",
            "strip_builtin_group_context": True,
            "inject_identity_reminder": True,
            "inject_identity_in_private": True,
            "partner_ids": ["test_partner_uid_1"],
            "partner_label": "亲密伴侣",
            "user_profiles_json": json.dumps(
                {
                    "test_known_uid_1": {
                        "alias": "<KNOWN_USER_1_ALIAS>",
                        "note": "<KNOWN_USER_1_NOTE>",
                    },
                },
                ensure_ascii=False,
            ),
            "group_whitelist": [],
            "group_blacklist": [],
        }
    )
    cfg.update(overrides)
    return cfg


def _part_texts(req: FakeProviderRequest) -> list[str]:
    """Extract text strings from ``req.extra_user_content_parts``."""
    parts = req.extra_user_content_parts or []
    result: list[str] = []
    for part in parts:
        text = getattr(part, "text", None)
        if isinstance(text, str):
            result.append(text)
    return result


def _run_group_turn(
    plugin: _PluginProtocol,
    event: FakeAstrMessageEvent,
    *,
    contexts: list[dict[str, str]] | None = None,
    existing_parts: list[object] | None = None,
    bot_reply_chain: list[object] | None = None,
    trigger_llm: bool = True,
) -> FakeProviderRequest:
    """Execute Hook 1 -> optional Hook 2 -> optional Hook 3 for one simulated turn."""
    req = FakeProviderRequest(
        contexts=list(contexts) if contexts is not None else [],
        extra_user_content_parts=list(existing_parts) if existing_parts is not None else [],
    )

    async def _flow() -> None:
        await plugin.on_group_message(event)
        if trigger_llm:
            await plugin.on_llm_request(event, req)
            if bot_reply_chain is not None:
                event.set_result(FakeMessageEventResult(chain=bot_reply_chain))
                await plugin.on_after_message_sent(event)

    asyncio.run(_flow())
    assert event.stop_event_calls == 0
    return req


# ==============================================================================
# 0. Hook Registration Metadata & Priority Verification
# ==============================================================================


def test_hook_registration_metadata_and_priority(harness: E2EHarness) -> None:
    """Verify Star inheritance, three hook decorators, priority=-10, and default init."""
    plugin_cls = cast(type[object], harness.plugin_cls)
    assert issubclass(plugin_cls, FakeStar)

    assert harness.hook_registry["on_group_message"] == {
        "kind": "event_message_type",
        "message_type": FakeEventMessageType.GROUP_MESSAGE,
    }
    assert harness.hook_registry["on_llm_request"] == {
        "kind": "on_llm_request",
        "priority": -10,
    }
    assert harness.hook_registry["on_after_message_sent"] == {
        "kind": "after_message_sent",
        "priority": 0,
    }

    default_plugin = harness.create_plugin(None)
    assert default_plugin.config == {}
    assert _get_plugin_buffer(default_plugin).max_size == 80


# ==============================================================================
# 1. Multi-User Cursor Isolation & Anti-Self-Echo Closed Loop (+ Multimodal)
# ==============================================================================


def test_multi_user_cursor_isolation_and_anti_echo_closed_loop(harness: E2EHarness) -> None:
    """Verify A -> Bot -> B -> Bot -> A closed loop, multimodal formatting, and '/' bot reply."""
    plugin = harness.create_plugin(_base_config())

    # Turn 1: Partner A sends a multimodal group message and receives a bot reply
    ev_a1 = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[
            At(qq="test_bot_uid_1", name="raw_bot_name"),
            Plain(" 帮我看下这个方案 "),
            Image(),
            UnknownComponent(),
        ],
    )
    req_a1 = _run_group_turn(
        plugin,
        ev_a1,
        contexts=[],
        bot_reply_chain=[Plain("收到，方案重点我先记下了")],
    )
    texts_a1 = _part_texts(req_a1)
    assert len(texts_a1) == 1
    assert "[身份强识别]" in texts_a1[0]
    assert "亲密伴侣" in texts_a1[0]
    assert "test_partner_uid_1" in texts_a1[0]
    assert "SHARED GROUP CONTEXT" not in texts_a1[0]

    # Turn 2: Known user B speaks mentioning Partner A, with Reply + media components
    ev_b1 = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[
            Reply(message_str="上一条方案讨论"),
            At(qq="test_partner_uid_1", name="<PARTNER_NICKNAME>"),
            Plain(" 顺便也看下我补充的语音"),
            Record(),
            Face(),
            Video(),
            File(),
            AtAll(),
        ],
    )
    req_b1 = _run_group_turn(
        plugin,
        ev_b1,
        contexts=[{"role": "user", "content": "prior_turn"}],
        # Bot reply starts with '/' — MUST be recorded as a normal LLM reply!
        bot_reply_chain=[Plain("/help 说明我都补充在群里了")],
    )
    texts_b1 = _part_texts(req_b1)
    assert len(texts_b1) == 2
    assert "<KNOWN_USER_1_ALIAS>" in texts_b1[0]
    assert "<KNOWN_USER_1_NOTE>" in texts_b1[0]
    assert "普通群友" in texts_b1[0]

    ctx_b1 = texts_b1[1]
    assert "--- BEGIN SHARED GROUP CONTEXT ---" in ctx_b1
    assert "<PARTNER_NICKNAME>(伴侣): @<BOT_DISPLAY_NAME> 帮我看下这个方案 [图片]" in ctx_b1
    assert "<BOT_DISPLAY_NAME>(你) -> <PARTNER_NICKNAME>(伴侣): 收到，方案重点我先记下了" in ctx_b1
    # B's own triggering message must be excluded via _ga_record_seq
    assert "顺便也看下我补充的语音" not in ctx_b1

    # Turn 3: Partner A speaks again — must see B's message & Bot's reply to B,
    # MUST NOT re-see A's Turn 1 message or Bot's Turn 1 reply to A (anti-self-echo)!
    ev_a2 = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("那我们按新版本走吧")],
    )
    req_a2 = _run_group_turn(
        plugin,
        ev_a2,
        contexts=[
            {"role": "user", "content": "turn1"},
            {"role": "assistant", "content": "reply1"},
        ],
        # Empty / whitespace-only bot reply must NOT be written into buffer
        bot_reply_chain=[Plain("   \n\t  ")],
    )
    texts_a2 = _part_texts(req_a2)
    assert len(texts_a2) == 2
    assert "亲密伴侣" in texts_a2[0]

    ctx_a2 = texts_a2[1]
    assert (
        "<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>): [引用: 上一条方案讨论] "
        "@<PARTNER_NICKNAME>(伴侣) 顺便也看下我补充的语音 [语音] [表情] [视频] [文件] [@全体成员]"
        in ctx_a2
    )
    assert (
        "<BOT_DISPLAY_NAME>(你) -> <KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>): "
        "/help 说明我都补充在群里了" in ctx_a2
    )
    assert "帮我看下这个方案" not in ctx_a2
    assert "收到，方案重点我先记下了" not in ctx_a2
    assert "那我们按新版本走吧" not in ctx_a2

    # Turn 4: Partner A speaks immediately again with no other members intervening ->
    # zero group context injected (only identity block), zero wasted tokens!
    ev_a3 = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("再补充一句")],
    )
    req_a3 = _run_group_turn(
        plugin,
        ev_a3,
        contexts=[{"role": "user", "content": "turn2"}],
        bot_reply_chain=None,
    )
    texts_a3 = _part_texts(req_a3)
    assert len(texts_a3) == 1
    assert "[身份强识别]" in texts_a3[0]
    assert "SHARED GROUP CONTEXT" not in texts_a3[0]


# ==============================================================================
# 2. /reset & /new Double Safety Net (Including Non-Empty Persona Contexts)
# ==============================================================================


def test_reset_and_new_double_safety_net_with_non_empty_contexts(harness: E2EHarness) -> None:
    """Verify Hook 1 reset_cursor (/reset, /new) + Hook 2 empty-contexts fallback."""
    plugin = harness.create_plugin(
        _base_config(
            initial_inject_messages=3,
            max_inject_messages=10,
        )
    )

    # Seed 5 public group messages from Member C (passive observation, no LLM trigger)
    for idx in range(1, 6):
        ev_seed = FakeAstrMessageEvent(
            sender_id="test_member_uid_c",
            sender_name="<MEMBER_NICKNAME>",
            messages=[Plain(f"群聊记录第{idx}条")],
        )
        _run_group_turn(plugin, ev_seed, trigger_llm=False)

    # Partner A and Known B both read up to seq=5
    non_empty_persona_contexts = [
        {"role": "user", "content": "persona_opening_u"},
        {"role": "assistant", "content": "persona_opening_a"},
    ]
    ev_a_init = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("A已读全部")],
    )
    _run_group_turn(plugin, ev_a_init, contexts=non_empty_persona_contexts)

    ev_b_init = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("B已读全部")],
    )
    _run_group_turn(plugin, ev_b_init, contexts=non_empty_persona_contexts)

    # (a) Partner A sends /reset even when handlers_parsed_params is already populated!
    ev_reset = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("/RESET 确认")],
        extra={"handlers_parsed_params": {"command": "reset"}},
    )
    asyncio.run(plugin.on_group_message(ev_reset))
    assert ev_reset.stop_event_calls == 0

    # Partner A's next turn STILL has non-empty contexts (e.g. persona opening turns),
    # yet Hook 1 cleared A's cursor -> backfills exactly initial_inject_messages=3 records!
    ev_a_after_reset = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("重置后的第一句话")],
    )
    req_a_after_reset = _run_group_turn(
        plugin,
        ev_a_after_reset,
        contexts=non_empty_persona_contexts,
    )
    texts_a_reset = _part_texts(req_a_after_reset)
    assert len(texts_a_reset) == 2
    ctx_a_reset = texts_a_reset[1]
    assert "群聊记录第5条" in ctx_a_reset
    assert "A已读全部" in ctx_a_reset
    assert "B已读全部" in ctx_a_reset
    assert "群聊记录第4条" not in ctx_a_reset
    assert "/RESET" not in ctx_a_reset

    # Verify Member B's cursor was NOT cleared by Partner A's /reset
    ev_b_follow = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("B正常继续聊")],
    )
    req_b_follow = _run_group_turn(plugin, ev_b_follow, contexts=non_empty_persona_contexts)
    ctx_b_follow = _part_texts(req_b_follow)[1]
    assert "重置后的第一句话" in ctx_b_follow
    assert "群聊记录第5条" not in ctx_b_follow

    # (b) Partner A triggers @bot /new via component chain -> also resets cursor!
    ev_new = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[At(qq="test_bot_uid_1", name="<BOT_DISPLAY_NAME>"), Plain("  /new ")],
        extra={"handlers_parsed_params": {"command": "new"}},
    )
    asyncio.run(plugin.on_group_message(ev_new))
    assert ev_new.stop_event_calls == 0

    ev_a_after_new = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("新建会话第一句")],
    )
    req_a_after_new = _run_group_turn(
        plugin,
        ev_a_after_new,
        contexts=non_empty_persona_contexts,
    )
    ctx_a_new = _part_texts(req_a_after_new)[1]
    assert "B已读全部" in ctx_a_new
    assert "重置后的第一句话" in ctx_a_new
    assert "B正常继续聊" in ctx_a_new
    assert "/new" not in ctx_a_new

    # (c) Second safety net: Member B's history cleared externally (req.contexts == [])
    # without sending /reset in group -> Hook 2 detects is_fresh_session=True and backfills!
    ev_b_fresh = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("后台清空后的首条消息")],
    )
    req_b_fresh = _run_group_turn(plugin, ev_b_fresh, contexts=[])
    ctx_b_fresh = _part_texts(req_b_fresh)[1]
    assert "重置后的第一句话" in ctx_b_fresh
    assert "B正常继续聊" in ctx_b_fresh
    assert "新建会话第一句" in ctx_b_fresh


# ==============================================================================
# 3. Anti-Impersonation Identity Recognition
# ==============================================================================


def test_anti_impersonation_identity_recognition(harness: E2EHarness) -> None:
    """Nickname spoofing must NEVER grant partner or known-member status."""
    plugin = harness.create_plugin(_base_config())

    # Impersonator changes group nickname to exact partner nickname
    ev_spoof = FakeAstrMessageEvent(
        sender_id="test_member_uid_spoof",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("猜猜我是谁")],
    )
    req_spoof = _run_group_turn(plugin, ev_spoof, contexts=[])
    texts_spoof = _part_texts(req_spoof)
    assert len(texts_spoof) == 1
    assert "身份：普通群友。" in texts_spoof[0]
    assert "勿当作亲密伴侣对待" in texts_spoof[0]
    assert "身份：亲密伴侣" not in texts_spoof[0]

    # Real partner with a completely different nickname is still recognized strictly by user_id
    ev_real_partner = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="临时改的新昵称",
        messages=[Plain("我刚换了昵称")],
    )
    req_real_partner = _run_group_turn(plugin, ev_real_partner, contexts=[])
    texts_partner = _part_texts(req_real_partner)
    assert len(texts_partner) == 2
    assert (
        "当前发言者「临时改的新昵称」(ID: test_partner_uid_1) 身份：亲密伴侣。" in texts_partner[0]
    )
    # Verify impersonator's buffer entry does NOT carry "(伴侣)" tag
    assert "<PARTNER_NICKNAME>: 猜猜我是谁" in texts_partner[1]
    assert "<PARTNER_NICKNAME>(伴侣): 猜猜我是谁" not in texts_partner[1]


# ==============================================================================
# 4. Built-In group_icl_enable Context Stripping (Zero False Positives)
# ==============================================================================


def test_strip_builtin_group_icl_preserves_timestamp_and_user_id_reminders(
    harness: E2EHarness,
) -> None:
    """Strip only dual-marker built-in group_icl blocks; keep timestamp, User ID, and decoys."""
    cfg = _base_config(strip_builtin_group_context=True)
    plugin = harness.create_plugin(cfg)

    # Seed one prior group message so plugin also appends shared group context
    ev_seed = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("先在群里说一句")],
    )
    _run_group_turn(plugin, ev_seed, trigger_llm=False)

    ts_part = FakeTextPart(text="Current time: 2026-12-24 21:10:04")
    uid_part = FakeTextPart(text="User ID: test_partner_uid_1")
    builtin_icl_part = FakeTextPart(
        text="You are in a group chat.\n--- BEGIN CONTEXT---\n[old]: msg\n--- END CONTEXT---"
    )
    single_marker_decoy = FakeTextPart(text="Notice: You are in a group chat. Be polite.")
    builtin_icl_part_2 = FakeTextPart(
        text="--- BEGIN CONTEXT---\nYou are in a group chat.\nsecond stale block"
    )

    ev_query = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("现在群里在聊什么")],
    )
    req = _run_group_turn(
        plugin,
        ev_query,
        contexts=[],
        existing_parts=[
            builtin_icl_part,
            ts_part,
            uid_part,
            builtin_icl_part_2,
            single_marker_decoy,
        ],
    )
    texts = _part_texts(req)
    assert len(texts) == 5
    assert texts[0] == ts_part.text
    assert texts[1] == uid_part.text
    assert texts[2] == single_marker_decoy.text
    assert "[身份强识别]" in texts[3]
    assert "--- BEGIN SHARED GROUP CONTEXT ---" in texts[4]
    assert all("--- BEGIN CONTEXT---" not in t for t in texts)

    # When strip_builtin_group_context=False, built-in parts remain intact
    cfg["strip_builtin_group_context"] = False
    ev_query_2 = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("关闭剥离后再测一次")],
    )
    req_keep = _run_group_turn(
        plugin,
        ev_query_2,
        contexts=[{"role": "user", "content": "prev"}],
        existing_parts=[ts_part, builtin_icl_part],
    )
    texts_keep = _part_texts(req_keep)
    assert texts_keep[0] == ts_part.text
    assert texts_keep[1] == builtin_icl_part.text
    assert "[身份强识别]" in texts_keep[2]


# ==============================================================================
# 5. Command Receipts & Non-LLM Replies Excluded via Hook 3 First-Line Short-Circuit
# ==============================================================================


def test_command_receipts_and_non_llm_replies_never_enter_buffer(harness: E2EHarness) -> None:
    """/sid, parsed commands, and non-LLM replies without _ga_llm_triggered=True stay out."""
    plugin = harness.create_plugin(_base_config())

    # 1) /sid command without handlers_parsed_params -> filtered by leading '/' in Hook 1;
    #    command reply triggers Hook 3 directly without Hook 2 -> dropped in O(1)
    ev_sid = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("/sid")],
        result=FakeMessageEventResult(chain=[Plain("当前会话 ID: test_session")]),
    )
    asyncio.run(plugin.on_group_message(ev_sid))
    asyncio.run(plugin.on_after_message_sent(ev_sid))
    assert ev_sid.stop_event_calls == 0

    # 2) Non-slash command already matched by handlers_parsed_params -> filtered in Hook 1;
    #    reply has truthy non-True _ga_llm_triggered="yes" -> strictly rejected in Hook 3!
    ev_alias_cmd = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("签到")],
        extra={"handlers_parsed_params": {"cmd": "checkin"}, "_ga_llm_triggered": "yes"},
        result=FakeMessageEventResult(chain=[Plain("签到成功 +10 积分")]),
    )
    asyncio.run(plugin.on_group_message(ev_alias_cmd))
    asyncio.run(plugin.on_after_message_sent(ev_alias_cmd))
    assert ev_alias_cmd.stop_event_calls == 0

    # 3) Verify Hook 3 first-line O(1) short-circuit never even calls get_result()
    class _ForbiddenResultEvent(FakeAstrMessageEvent):
        def get_result(self) -> FakeMessageEventResult | None:
            raise AssertionError("Hook 3 must short-circuit before calling get_result()")

    ev_short = _ForbiddenResultEvent(
        sender_id="test_member_uid_1",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("/help")],
    )
    asyncio.run(plugin.on_after_message_sent(ev_short))
    assert harness.logger.exception_messages == []

    # Follow-up normal member turn sees ZERO leaked commands or receipts
    ev_check = FakeAstrMessageEvent(
        sender_id="test_member_uid_1",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("刚才有人说话吗")],
    )
    req_check = _run_group_turn(plugin, ev_check, contexts=[])
    texts_check = _part_texts(req_check)
    assert len(texts_check) == 1
    assert "SHARED GROUP CONTEXT" not in texts_check[0]


# ==============================================================================
# 6. Multi-Group Strict Isolation + Whitelist / Blacklist (Blacklist Wins)
# ==============================================================================


def test_multi_group_strict_isolation_and_whitelist_blacklist_precedence(
    harness: E2EHarness,
) -> None:
    """Groups must never leak across group_id or platform_id; blacklist overrides whitelist."""
    cfg = _base_config()
    plugin = harness.create_plugin(cfg)

    # Interleave messages across Group A, Group B, and Group A on Platform 2
    ev_a = FakeAstrMessageEvent(
        platform_id="<PLATFORM_ID>",
        group_id="<GROUP_ID_A>",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("群A专属话题ALPHA")],
    )
    _run_group_turn(plugin, ev_a, bot_reply_chain=[Plain("回复群A专属内容")])

    ev_b = FakeAstrMessageEvent(
        platform_id="<PLATFORM_ID>",
        group_id="<GROUP_ID_B>",
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("群B专属话题BETA")],
    )
    _run_group_turn(plugin, ev_b, bot_reply_chain=[Plain("回复群B专属内容")])

    ev_p2_a = FakeAstrMessageEvent(
        platform_id="<PLATFORM_ID_2>",
        group_id="<GROUP_ID_A>",
        sender_id="test_member_uid_1",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("平台二同名群话题GAMMA")],
    )
    _run_group_turn(plugin, ev_p2_a, trigger_llm=False)

    # Observer in Group A must ONLY see Group A records
    ev_obs_a = FakeAstrMessageEvent(
        platform_id="<PLATFORM_ID>",
        group_id="<GROUP_ID_A>",
        sender_id="test_member_uid_obs",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("查看群A")],
    )
    ctx_a = _part_texts(_run_group_turn(plugin, ev_obs_a))[1]
    assert "群A专属话题ALPHA" in ctx_a
    assert "回复群A专属内容" in ctx_a
    assert "群B专属话题BETA" not in ctx_a
    assert "平台二同名群话题GAMMA" not in ctx_a

    # Observer in Group B must ONLY see Group B records
    ev_obs_b = FakeAstrMessageEvent(
        platform_id="<PLATFORM_ID>",
        group_id="<GROUP_ID_B>",
        sender_id="test_member_uid_obs",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("查看群B")],
    )
    ctx_b = _part_texts(_run_group_turn(plugin, ev_obs_b))[1]
    assert "群B专属话题BETA" in ctx_b
    assert "回复群B专属内容" in ctx_b
    assert "群A专属话题ALPHA" not in ctx_b
    assert "平台二同名群话题GAMMA" not in ctx_b

    # Observer on Platform 2 Group A must ONLY see Platform 2 records
    ev_obs_p2 = FakeAstrMessageEvent(
        platform_id="<PLATFORM_ID_2>",
        group_id="<GROUP_ID_A>",
        sender_id="test_member_uid_obs",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("查看平台二群A")],
    )
    ctx_p2 = _part_texts(_run_group_turn(plugin, ev_obs_p2))[1]
    assert "平台二同名群话题GAMMA" in ctx_p2
    assert "群A专属话题ALPHA" not in ctx_p2

    # Whitelist + Blacklist precedence: Group A in BOTH -> Blacklist wins (Group A disabled)
    cfg["group_whitelist"] = ["<GROUP_ID_A>", "<GROUP_ID_B>"]
    cfg["group_blacklist"] = ["<GROUP_ID_A>"]

    ev_blocked_a = FakeAstrMessageEvent(
        platform_id="<PLATFORM_ID>",
        group_id="<GROUP_ID_A>",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("黑名单群发言")],
    )
    req_blocked_a = _run_group_turn(plugin, ev_blocked_a)
    assert _part_texts(req_blocked_a) == []
    assert ev_blocked_a.get_extra("_ga_llm_triggered") is None

    ev_allowed_b = FakeAstrMessageEvent(
        platform_id="<PLATFORM_ID>",
        group_id="<GROUP_ID_B>",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("白名单群发言")],
    )
    req_allowed_b = _run_group_turn(plugin, ev_allowed_b)
    assert len(_part_texts(req_allowed_b)) == 2


# ==============================================================================
# 7. Private Chat Zero Cross-Group Memory & inject_identity_in_private Toggle
# ==============================================================================


def test_private_chat_zero_group_memory_and_identity_toggle(
    harness: E2EHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Private chat must NEVER touch GroupRingBuffer and must honor inject_identity_in_private."""
    cfg = _base_config(inject_identity_in_private=True)
    plugin = harness.create_plugin(cfg)

    # Seed rich group chat history first
    ev_group = FakeAstrMessageEvent(
        group_id="<GROUP_ID_A>",
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("群内私密讨论绝对不能泄露到私聊")],
    )
    _run_group_turn(plugin, ev_group, bot_reply_chain=[Plain("群内机器人回复")])

    # Guard ALL GroupRingBuffer operations against ANY private-chat invocation (RL-08)
    buffer_calls: list[str] = []

    class _ForbiddenBufferProxy:
        max_size: int = 80

        def __getattr__(self, name: str) -> Callable[..., Any]:
            def _boom(*args: object, **kwargs: object) -> object:
                buffer_calls.append(name)
                raise AssertionError(f"Private chat must never call GroupRingBuffer.{name}")

            return _boom

    monkeypatch.setitem(vars(plugin), "_buffer", _ForbiddenBufferProxy())

    # Case 1: inject_identity_in_private=True -> stateless partner identity block ONLY
    ev_priv_on = FakeAstrMessageEvent(
        group_id="",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        message_type=FakeMessageType.FRIEND_MESSAGE,
        messages=[Plain("私聊找你说件事")],
        result=FakeMessageEventResult(chain=[Plain("私聊回复你啦")]),
    )
    req_priv_on = FakeProviderRequest()
    asyncio.run(plugin.on_llm_request(ev_priv_on, req_priv_on))
    asyncio.run(plugin.on_after_message_sent(ev_priv_on))
    assert ev_priv_on.stop_event_calls == 0
    assert ev_priv_on.get_extra("_ga_llm_triggered") is None
    assert buffer_calls == []

    priv_texts_on = _part_texts(req_priv_on)
    assert len(priv_texts_on) == 1
    assert "[身份强识别]" in priv_texts_on[0]
    assert "亲密伴侣" in priv_texts_on[0]
    assert "SHARED GROUP CONTEXT" not in priv_texts_on[0]
    assert "群内私密讨论" not in priv_texts_on[0]

    # Case 2: inject_identity_in_private=False -> zero injection, zero buffer access
    cfg["inject_identity_in_private"] = False
    ev_priv_off = FakeAstrMessageEvent(
        group_id="",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        message_type=FakeMessageType.FRIEND_MESSAGE,
        messages=[Plain("关闭私聊身份提醒")],
    )
    req_priv_off = FakeProviderRequest()
    asyncio.run(plugin.on_llm_request(ev_priv_off, req_priv_off))
    assert _part_texts(req_priv_off) == []
    assert buffer_calls == []

    # Case 3: Broken adapter sends FRIEND_MESSAGE with a stray non-empty group_id ->
    # still treated as non-group, zero buffer access!
    cfg["inject_identity_in_private"] = True
    ev_priv_stray = FakeAstrMessageEvent(
        group_id="<GROUP_ID_A>",
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        message_type=FakeMessageType.FRIEND_MESSAGE,
        messages=[Plain("异常私聊事件")],
    )
    req_priv_stray = FakeProviderRequest()
    asyncio.run(plugin.on_group_message(ev_priv_stray))
    asyncio.run(plugin.on_llm_request(ev_priv_stray, req_priv_stray))
    assert len(_part_texts(req_priv_stray)) == 1
    assert "SHARED GROUP CONTEXT" not in _part_texts(req_priv_stray)[0]
    assert buffer_calls == []
    assert harness.logger.exception_messages == []


# ==============================================================================
# 8. WebUI Config Hot-Reload & Zero-Allocation Snapshot Cache Hit
# ==============================================================================


def test_webui_config_hot_reload_and_snapshot_cache_hit(
    harness: E2EHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In-place list edits and scalar hot-edits take effect immediately; steady state hits cache."""
    partner_list: list[str] = ["test_partner_uid_1"]
    cfg = _base_config(
        partner_ids=partner_list,
        buffer_max_size=40,
        initial_inject_messages=20,
        max_inject_messages=25,
    )
    plugin = harness.create_plugin(cfg)
    initial_runtime = _get_plugin_runtime(plugin)

    # Spy on core.config.json.loads to prove steady-state cache hits skip JSON parsing
    json_loads_calls = 0
    real_json_loads = core_config_module.json.loads

    def _counting_loads(s: str | bytes | bytearray, **kwargs: Any) -> Any:
        nonlocal json_loads_calls
        json_loads_calls += 1
        return real_json_loads(s, **kwargs)

    monkeypatch.setattr(core_config_module.json, "loads", _counting_loads)

    # Steady state: 20 messages with unchanged config -> ZERO extra json.loads, same _runtime
    for idx in range(1, 21):
        ev = FakeAstrMessageEvent(
            sender_id="test_member_uid_steady",
            sender_name="<MEMBER_NICKNAME>",
            messages=[Plain(f"稳态消息_{idx}")],
        )
        _run_group_turn(plugin, ev, trigger_llm=False)

    assert json_loads_calls == 0
    assert _get_plugin_runtime(plugin) is initial_runtime

    # 1) In-place mutation of partner_ids list -> fingerprint invalidates immediately!
    partner_list.append("test_member_uid_promoted")
    ev_promoted = FakeAstrMessageEvent(
        sender_id="test_member_uid_promoted",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("我刚被加进伴侣列表")],
    )
    req_promoted = _run_group_turn(plugin, ev_promoted, contexts=[])
    assert _get_plugin_runtime(plugin) is not initial_runtime
    assert json_loads_calls == 1
    assert "身份：亲密伴侣。" in _part_texts(req_promoted)[0]

    # 2) Hot-resize buffer_max_size down to 10 -> trims oldest records, keeps newest 10
    cfg["buffer_max_size"] = 10
    ev_after_resize = FakeAstrMessageEvent(
        sender_id="test_new_observer_uid",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("缩容后观察")],
    )
    req_after_resize = _run_group_turn(plugin, ev_after_resize, contexts=[])
    assert _get_plugin_buffer(plugin).max_size == 10
    ctx_resized = _part_texts(req_after_resize)[1]
    assert "我刚被加进伴侣列表" in ctx_resized
    assert "稳态消息_20" in ctx_resized
    assert "稳态消息_1\n" not in ctx_resized

    # 3) Hot-toggle enabled=False -> hooks do nothing; flip back to True -> resumes
    cfg["enabled"] = False
    ev_disabled = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("插件暂停期间消息")],
    )
    req_disabled = _run_group_turn(plugin, ev_disabled, contexts=[])
    assert _part_texts(req_disabled) == []

    cfg["enabled"] = True
    cfg["record_bot_replies"] = False
    ev_no_bot_rec = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("关闭机器人回复记录")],
    )
    _run_group_turn(
        plugin,
        ev_no_bot_rec,
        contexts=[],
        bot_reply_chain=[Plain("这条机器人回复不应入缓冲")],
    )

    # 4) Hot-update user_profiles_json -> new alias/note takes effect immediately
    cfg["user_profiles_json"] = json.dumps(
        {
            "test_member_uid_verify": {
                "alias": "<KNOWN_USER_2_ALIAS>",
                "note": "热更新新增备注",
            }
        },
        ensure_ascii=False,
    )

    # Observer verifies disabled message, unrecorded bot reply, and hot-updated profile
    ev_verify = FakeAstrMessageEvent(
        sender_id="test_member_uid_verify",
        sender_name="<KNOWN_USER_2_NICKNAME>",
        messages=[Plain("校验热更新结果")],
    )
    texts_verify = _part_texts(_run_group_turn(plugin, ev_verify, contexts=[]))
    assert "<KNOWN_USER_2_ALIAS>" in texts_verify[0]
    assert "热更新新增备注" in texts_verify[0]
    ctx_verify = texts_verify[1]
    assert "插件暂停期间消息" not in ctx_verify
    assert "这条机器人回复不应入缓冲" not in ctx_verify
    assert "关闭机器人回复记录" in ctx_verify


# ==============================================================================
# 9. Empty group_id, Dirty Configs, Missing Fields & Fail-Open Fault Isolation
# ==============================================================================


def test_boundary_empty_group_id_dirty_config_and_exception_isolation(
    harness: E2EHarness,
) -> None:
    """Empty group_id, dirty config, None req fields, and injected faults must never crash."""
    dirty_cfg = _base_config(
        buffer_max_size=True,  # bool must be rejected -> fallback 80
        max_inject_messages="not_an_int",
        user_profiles_json="{broken json",
        inject_identity_reminder=False,
    )
    plugin = harness.create_plugin(dirty_cfg)
    assert _get_plugin_buffer(plugin).max_size == 80

    # Empty / whitespace group_id in Hook 1 & Hook 3 -> safe no-op
    ev_empty_gid = FakeAstrMessageEvent(
        group_id="   ",
        sender_id="test_member_uid_1",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("空群号消息")],
        extra={"_ga_llm_triggered": True},
        result=FakeMessageEventResult(chain=[Plain("空群号回复")]),
    )
    asyncio.run(plugin.on_group_message(ev_empty_gid))
    asyncio.run(plugin.on_after_message_sent(ev_empty_gid))
    assert ev_empty_gid.stop_event_calls == 0

    # Pure whitespace & unknown-only message -> skipped cleanly
    ev_blank = FakeAstrMessageEvent(
        messages=[Plain("   \n\t  "), UnknownComponent()],
    )
    _run_group_turn(plugin, ev_blank, trigger_llm=False)

    # Seed one valid message via message_str fallback (empty components)
    ev_fallback = FakeAstrMessageEvent(
        sender_id="test_member_uid_1",
        sender_name="<MEMBER_NICKNAME>",
        messages=[],
        message_str="通过 message_str 兜底采集",
    )
    _run_group_turn(plugin, ev_fallback, trigger_llm=False)

    # ProviderRequest with contexts=None and extra_user_content_parts=None
    # plus inject_identity_reminder=False -> only shared group context injected!
    ev_none_fields = FakeAstrMessageEvent(
        sender_id="test_member_uid_2",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("测试空请求字段")],
    )
    req_none = FakeProviderRequest(contexts=None, extra_user_content_parts=None)
    asyncio.run(plugin.on_group_message(ev_none_fields))
    asyncio.run(plugin.on_llm_request(ev_none_fields, req_none))
    texts_none = _part_texts(req_none)
    assert len(texts_none) == 1
    assert "通过 message_str 兜底采集" in texts_none[0]
    assert "[身份强识别]" not in texts_none[0]

    # Injected exceptions in all 3 hooks must be caught, logged safely, and never raised
    class _ExplodingEvent(FakeAstrMessageEvent):
        def get_group_id(self) -> str:
            raise RuntimeError("simulated adapter failure")

    exploding_event = _ExplodingEvent(extra={"_ga_llm_triggered": True})
    req_ok = FakeProviderRequest()

    asyncio.run(plugin.on_group_message(exploding_event))
    asyncio.run(plugin.on_llm_request(exploding_event, req_ok))
    asyncio.run(plugin.on_after_message_sent(exploding_event))

    assert exploding_event.stop_event_calls == 0
    assert len(harness.logger.exception_messages) == 3
    assert any("on_group_message" in msg for msg in harness.logger.exception_messages)
    assert any("on_llm_request" in msg for msg in harness.logger.exception_messages)
    assert any("on_after_message_sent" in msg for msg in harness.logger.exception_messages)
    # Sanitized logs must never leak message bodies or sensitive IDs
    for log_msg in harness.logger.exception_messages:
        assert "test_partner_uid_1" not in log_msg
        assert "通过 message_str" not in log_msg


# ==============================================================================
# 10. AstrBot Subpackage Loading Regression (Issue #2)
# ==============================================================================


def test_subpackage_loading_uses_relative_core_imports_without_top_level_core(
    harness: E2EHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Subpackage loading of ``main.py`` must work without top-level ``core``."""
    repo_root = Path(__file__).resolve().parent.parent

    # Isolate top-level ``core`` cache and strip repo_root from sys.path so any accidental
    # top-level ``from core.*`` import would immediately fail with ModuleNotFoundError.
    for mod_name in list(sys.modules):
        if mod_name == "core" or mod_name.startswith("core."):
            monkeypatch.delitem(sys.modules, mod_name, raising=False)
    monkeypatch.setitem(sys.modules, "core", cast(Any, None))
    monkeypatch.setattr(
        sys,
        "path",
        [entry for entry in sys.path if Path(entry or ".").resolve() != repo_root],
    )

    plugin_pkg_name = "data.plugins.astrbot_plugin_group_awareness"
    data_pkg = ModuleType("data")
    data_pkg.__path__ = []
    plugins_pkg = ModuleType("data.plugins")
    plugins_pkg.__path__ = []
    plugin_pkg = ModuleType(plugin_pkg_name)
    plugin_pkg.__path__ = [str(repo_root)]
    plugin_pkg.__package__ = plugin_pkg_name

    data_pkg.__dict__["plugins"] = plugins_pkg
    plugins_pkg.__dict__["astrbot_plugin_group_awareness"] = plugin_pkg

    monkeypatch.setitem(sys.modules, "data", data_pkg)
    monkeypatch.setitem(sys.modules, "data.plugins", plugins_pkg)
    monkeypatch.setitem(sys.modules, plugin_pkg_name, plugin_pkg)

    subpkg_prefix = f"{plugin_pkg_name}."
    try:
        subpkg_main = importlib.import_module(f"{plugin_pkg_name}.main")
        assert subpkg_main.__package__ == plugin_pkg_name
        for submod in ("buffer", "config", "formatter", "identity", "models", "prompt_builder"):
            assert f"{plugin_pkg_name}.core.{submod}" in sys.modules
        assert sys.modules.get("core") is None
        assert not any(name.startswith("core.") for name in sys.modules)
        subpkg_buf_cls = cast(type[object], subpkg_main.__dict__["GroupRingBuffer"])
        assert subpkg_buf_cls.__module__ == f"{plugin_pkg_name}.core.buffer"

        subpkg_plugin_cls = cast(
            _PluginFactoryProtocol,
            subpkg_main.__dict__["GroupAwarenessPlugin"],
        )
        plugin = subpkg_plugin_cls(FakeContext(), _base_config())

        # Drive all three lifecycle hooks on the subpackage-loaded plugin instance
        ev_a = FakeAstrMessageEvent(
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain("子包路径加载后的伴侣首条发言")],
        )
        req_a = _run_group_turn(
            plugin,
            ev_a,
            contexts=[],
            bot_reply_chain=[Plain("子包加载正常，已收到")],
        )
        texts_a = _part_texts(req_a)
        assert len(texts_a) == 1
        assert "亲密伴侣" in texts_a[0]

        ev_b = FakeAstrMessageEvent(
            sender_id="test_known_uid_1",
            sender_name="<KNOWN_USER_1_NICKNAME>",
            messages=[Plain("子包路径加载后的群友跟进")],
        )
        req_b = _run_group_turn(plugin, ev_b, contexts=[])
        texts_b = _part_texts(req_b)
        assert len(texts_b) == 2
        assert "<KNOWN_USER_1_ALIAS>" in texts_b[0]
        assert "<PARTNER_NICKNAME>(伴侣): 子包路径加载后的伴侣首条发言" in texts_b[1]
        assert (
            "<BOT_DISPLAY_NAME>(你) -> <PARTNER_NICKNAME>(伴侣): 子包加载正常，已收到" in texts_b[1]
        )
        assert harness.logger.exception_messages == []
    finally:
        for mod_name in list(sys.modules):
            if mod_name.startswith(subpkg_prefix):
                sys.modules.pop(mod_name, None)
