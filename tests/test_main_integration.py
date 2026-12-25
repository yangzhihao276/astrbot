"""Pure offline end-to-end simulation tests for ``main.py`` (Wave 3 + Wave 5 / T5.4).

Injects lightweight fake ``astrbot.*`` modules into ``sys.modules`` via
``monkeypatch`` (fully restored on teardown), imports and instantiates the real
``GroupAwarenessPlugin`` from ``main.py``, and drives all three hooks (including
a simulated AstrBot v4.30.5 ``ProcessStage`` consuming Hook 1's async generator)
across all v0.1.0 regression and v0.2.0 follow-up / intent-gate E2E scenarios.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from types import ModuleType
from typing import Any, Protocol, TypeVar, cast

import pytest

import core.config as core_config_module
from core.buffer import GroupRingBuffer
from core.followup import FollowupTracker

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


@dataclass
class FakeConversation:
    """Minimal stand-in for AstrBot ``Conversation``."""

    cid: str
    history: list[dict[str, str]] = field(default_factory=lambda: [])


class FakeConversationManager:
    """Minimal stand-in for AstrBot ``ConversationManager``."""

    def __init__(self) -> None:
        self._curr_cids: dict[str, str] = {}
        self._conversations: dict[tuple[str, str], FakeConversation] = {}
        self.new_conversation_calls: int = 0
        self.lookup_calls: list[tuple[str, str]] = []
        self.lookup_exc: Exception | None = None

    def set_conversation(
        self,
        umo: str,
        cid: str,
        history: list[dict[str, str]] | None = None,
    ) -> FakeConversation:
        conv = FakeConversation(cid=cid, history=list(history) if history is not None else [])
        self._curr_cids[umo] = cid
        self._conversations[(umo, cid)] = conv
        return conv

    def set_dangling_cid(self, umo: str, cid: str) -> None:
        """Bind a current cid whose conversation object is missing."""
        self._curr_cids[umo] = cid
        self._conversations.pop((umo, cid), None)

    def clear_conversation(self, umo: str) -> None:
        cid = self._curr_cids.pop(umo, None)
        if cid is not None:
            self._conversations.pop((umo, cid), None)

    async def get_curr_conversation_id(self, umo: str) -> str | None:
        self.lookup_calls.append(("get_curr_conversation_id", umo))
        if self.lookup_exc is not None:
            raise self.lookup_exc
        return self._curr_cids.get(umo)

    async def get_conversation(self, umo: str, cid: str) -> FakeConversation | None:
        self.lookup_calls.append(("get_conversation", f"{umo}:{cid}"))
        if self.lookup_exc is not None:
            raise self.lookup_exc
        return self._conversations.get((umo, cid))

    async def new_conversation(self, umo: str) -> str:
        self.new_conversation_calls += 1
        raise AssertionError(f"Plugin must never create a new conversation for {umo}")


@dataclass
class FakeLLMResponse:
    """Minimal stand-in for AstrBot ``LLMResponse``."""

    completion_text: str | None = None


class FakeIntentProvider:
    """Configurable offline lightweight provider for Stage-2 intent gate tests."""

    def __init__(
        self,
        *,
        answer: str | None = "YES",
        delay_seconds: float = 0.0,
        exc: Exception | None = None,
        started_event: asyncio.Event | None = None,
        release_event: asyncio.Event | None = None,
        on_call: Callable[[], None] | None = None,
    ) -> None:
        self.answer = answer
        self.delay_seconds = delay_seconds
        self.exc = exc
        self.started_event = started_event
        self.release_event = release_event
        self.on_call = on_call
        self.calls: list[dict[str, object]] = []

    async def text_chat(self, **kwargs: object) -> FakeLLMResponse:
        self.calls.append(dict(kwargs))
        if self.on_call is not None:
            self.on_call()
        if self.started_event is not None:
            self.started_event.set()
        if self.release_event is not None:
            await self.release_event.wait()
        if self.delay_seconds > 0.0:
            await asyncio.sleep(self.delay_seconds)
        if self.exc is not None:
            raise self.exc
        return FakeLLMResponse(completion_text=self.answer)


class FakeContext:
    """Minimal stand-in for ``astrbot.api.star.Context``."""

    def __init__(
        self,
        *,
        conversation_manager: FakeConversationManager | None = None,
        providers: dict[str, object] | None = None,
    ) -> None:
        self.conversation_manager: FakeConversationManager | None = (
            conversation_manager if conversation_manager is not None else FakeConversationManager()
        )
        self._providers: dict[str, object] = dict(providers) if providers is not None else {}
        self.provider_lookup_calls: list[str] = []

    def register_provider(self, provider_id: str, provider: object) -> None:
        self._providers[provider_id] = provider

    def get_provider_by_id(self, provider_id: str) -> object | None:
        self.provider_lookup_calls.append(provider_id)
        return self._providers.get(provider_id)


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
    prompt: str = ""
    session_id: str = ""
    image_urls: list[str] = field(default_factory=lambda: [])
    conversation: FakeConversation | None = None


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
    sender_id: str | int | None = None
    qq: str | int | None = None


@dataclass
class Image:
    file_path: str | None = "mock_images/default.png"
    convert_exc: Exception | None = None
    convert_calls: int = 0

    async def convert_to_file_path(self) -> str | None:
        self.convert_calls += 1
        if self.convert_exc is not None:
            raise self.convert_exc
        return self.file_path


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
        session_id: str | None = None,
        result: FakeMessageEventResult | None = None,
        extra: dict[str, object] | None = None,
        is_at_or_wake_command: bool = False,
        has_send_oper: bool = False,
        stopped: bool = False,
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
        if session_id is not None:
            self.session_id = session_id
        elif message_type == FakeMessageType.GROUP_MESSAGE and group_id:
            self.session_id = f"{sender_id}_{group_id}"
        else:
            self.session_id = sender_id
        self._result = result
        self._extra: dict[str, object] = dict(extra) if extra is not None else {}
        self.is_at_or_wake_command: bool = is_at_or_wake_command
        self._has_send_oper: bool = has_send_oper
        self._stopped: bool = stopped
        self.stop_event_calls: int = 0
        self.request_llm_calls: list[dict[str, object]] = []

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

    def is_stopped(self) -> bool:
        return self._stopped

    def stop_event(self) -> None:
        self.stop_event_calls += 1

    def request_llm(
        self,
        *,
        prompt: str = "",
        session_id: str = "",
        image_urls: list[str] | None = None,
        contexts: list[dict[str, str]] | None = None,
        conversation: FakeConversation | None = None,
        **kwargs: object,
    ) -> FakeProviderRequest:
        call_record: dict[str, object] = {
            "prompt": prompt,
            "session_id": session_id,
            "image_urls": list(image_urls) if image_urls is not None else [],
            "conversation": conversation,
        }
        if contexts is not None:
            call_record["contexts"] = list(contexts)
        call_record.update(kwargs)
        self.request_llm_calls.append(call_record)
        hydrated_contexts = (
            list(conversation.history)
            if conversation is not None
            else (list(contexts) if contexts is not None else [])
        )
        return FakeProviderRequest(
            contexts=hydrated_contexts,
            extra_user_content_parts=[],
            prompt=prompt,
            session_id=session_id,
            image_urls=list(image_urls) if image_urls is not None else [],
            conversation=conversation,
        )


class FakeLogger:
    """Captures ``exception()`` and ``warning()`` calls for fault-isolation assertions."""

    def __init__(self) -> None:
        self.exception_messages: list[str] = []
        self.warning_messages: list[str] = []
        self._delegate = logging.getLogger("tests.fake_astrbot")

    def exception(self, msg: str, *args: object) -> None:
        formatted = msg % args if args else msg
        self.exception_messages.append(formatted)
        self._delegate.debug("Captured hook exception log: %s", formatted)

    def warning(self, msg: str, *args: object) -> None:
        formatted = msg % args if args else msg
        self.warning_messages.append(formatted)
        self._delegate.debug("Captured hook warning log: %s", formatted)

    def info(self, msg: str, *args: object) -> None:
        self._delegate.debug(msg, *args)


class _PluginProtocol(Protocol):
    """Typed view of ``main.GroupAwarenessPlugin`` for strict pyright in tests."""

    config: dict[str, Any]
    context: FakeContext

    def on_group_message(
        self,
        event: FakeAstrMessageEvent,
    ) -> AsyncIterator[FakeProviderRequest]: ...

    async def on_llm_request(
        self,
        event: FakeAstrMessageEvent,
        req: FakeProviderRequest,
    ) -> None: ...

    async def on_after_message_sent(self, event: FakeAstrMessageEvent) -> None: ...


def _get_plugin_buffer(plugin: _PluginProtocol) -> GroupRingBuffer:
    """Inspect the plugin's internal ring buffer in white-box E2E assertions."""
    return cast(GroupRingBuffer, vars(plugin)["_buffer"])


def _get_plugin_tracker(plugin: _PluginProtocol) -> FollowupTracker:
    """Inspect the plugin's internal follow-up tracker in white-box E2E assertions."""
    return cast(FollowupTracker, vars(plugin)["_followup_tracker"])


def _get_plugin_in_flight(plugin: _PluginProtocol) -> set[tuple[str, str]]:
    """Inspect the plugin's internal in-flight concurrency guard set."""
    return cast(set[tuple[str, str]], vars(plugin)["_followup_in_flight"])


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

    def create_plugin(
        self,
        config: dict[str, Any] | None = None,
        *,
        context: FakeContext | None = None,
    ) -> _PluginProtocol:
        return self.plugin_cls(context if context is not None else FakeContext(), config)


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


async def _consume_group_message(
    plugin: _PluginProtocol,
    event: FakeAstrMessageEvent,
) -> list[FakeProviderRequest]:
    """Consume Hook 1's async generator to exhaustion like AstrBot's ``ProcessStage``."""
    yielded: list[FakeProviderRequest] = []
    async for req in plugin.on_group_message(event):
        yielded.append(req)
    return yielded


def _drain_group_message(
    plugin: _PluginProtocol,
    event: FakeAstrMessageEvent,
) -> list[FakeProviderRequest]:
    """Synchronously drain Hook 1's async generator and assert zero ``stop_event()`` calls."""
    yielded = asyncio.run(_consume_group_message(plugin, event))
    assert event.stop_event_calls == 0
    return yielded


@dataclass
class ProcessStageOutcome:
    """Result returned by the offline AstrBot v4.30.5 ``ProcessStage`` simulator."""

    yielded_requests: list[FakeProviderRequest]
    executed_requests: list[FakeProviderRequest]


async def _simulate_process_stage_async(
    plugin: _PluginProtocol,
    event: FakeAstrMessageEvent,
    *,
    explicit_contexts: list[dict[str, str]] | None = None,
    existing_parts: list[object] | None = None,
    bot_reply_chain: list[object] | None = None,
    run_explicit_llm: bool | None = None,
) -> ProcessStageOutcome:
    """Simulate AstrBot v4.30.5 ``ProcessStage`` driving Hook 1 -> Hook 2 -> Hook 3.

    When Hook 1 yields a ``ProviderRequest`` (natural follow-up), this driver
    automatically feeds that request into Hook 2 (``on_llm_request``) and Hook 3
    (``on_after_message_sent``). When Hook 1 yields nothing and the event was
    explicitly woken (``run_explicit_llm`` or ``event.is_at_or_wake_command``),
    it drives the host's normal LLM pipeline through Hook 2 and Hook 3.
    """
    yielded_requests: list[FakeProviderRequest] = []
    executed_requests: list[FakeProviderRequest] = []

    async for req in plugin.on_group_message(event):
        yielded_requests.append(req)
        if existing_parts:
            req.extra_user_content_parts = list(existing_parts)
        await plugin.on_llm_request(event, req)
        executed_requests.append(req)
        if bot_reply_chain is not None:
            event.set_result(FakeMessageEventResult(chain=bot_reply_chain))
            await plugin.on_after_message_sent(event)

    should_run_explicit = (
        run_explicit_llm if run_explicit_llm is not None else event.is_at_or_wake_command
    )
    if not yielded_requests and should_run_explicit:
        explicit_req = FakeProviderRequest(
            contexts=list(explicit_contexts) if explicit_contexts is not None else [],
            extra_user_content_parts=list(existing_parts) if existing_parts is not None else [],
        )
        await plugin.on_llm_request(event, explicit_req)
        executed_requests.append(explicit_req)
        if bot_reply_chain is not None:
            event.set_result(FakeMessageEventResult(chain=bot_reply_chain))
            await plugin.on_after_message_sent(event)

    assert event.stop_event_calls == 0
    return ProcessStageOutcome(
        yielded_requests=yielded_requests,
        executed_requests=executed_requests,
    )


def _simulate_process_stage(
    plugin: _PluginProtocol,
    event: FakeAstrMessageEvent,
    *,
    explicit_contexts: list[dict[str, str]] | None = None,
    existing_parts: list[object] | None = None,
    bot_reply_chain: list[object] | None = None,
    run_explicit_llm: bool | None = None,
) -> ProcessStageOutcome:
    """Synchronous wrapper around ``_simulate_process_stage_async``."""
    return asyncio.run(
        _simulate_process_stage_async(
            plugin,
            event,
            explicit_contexts=explicit_contexts,
            existing_parts=existing_parts,
            bot_reply_chain=bot_reply_chain,
            run_explicit_llm=run_explicit_llm,
        )
    )


def _run_group_turn(
    plugin: _PluginProtocol,
    event: FakeAstrMessageEvent,
    *,
    contexts: list[dict[str, str]] | None = None,
    existing_parts: list[object] | None = None,
    bot_reply_chain: list[object] | None = None,
    trigger_llm: bool = True,
) -> FakeProviderRequest:
    """Execute Hook 1 -> optional Hook 2 -> optional Hook 3 for one v0.1.0-style turn."""
    req = FakeProviderRequest(
        contexts=list(contexts) if contexts is not None else [],
        extra_user_content_parts=list(existing_parts) if existing_parts is not None else [],
    )

    async def _flow() -> None:
        yielded = await _consume_group_message(plugin, event)
        assert yielded == []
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
    assert _drain_group_message(plugin, ev_reset) == []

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
    assert _drain_group_message(plugin, ev_new) == []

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
    assert _drain_group_message(plugin, ev_sid) == []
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
    assert _drain_group_message(plugin, ev_alias_cmd) == []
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
    assert _drain_group_message(plugin, ev_priv_stray) == []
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
    assert _drain_group_message(plugin, ev_empty_gid) == []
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
    assert _drain_group_message(plugin, ev_none_fields) == []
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

    assert _drain_group_message(plugin, exploding_event) == []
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
        for submod in (
            "buffer",
            "config",
            "followup",
            "formatter",
            "identity",
            "models",
            "prompt_builder",
        ):
            assert f"{plugin_pkg_name}.core.{submod}" in sys.modules
        assert sys.modules.get("core") is None
        assert not any(name.startswith("core.") for name in sys.modules)
        subpkg_buf_cls = cast(type[object], subpkg_main.__dict__["GroupRingBuffer"])
        assert subpkg_buf_cls.__module__ == f"{plugin_pkg_name}.core.buffer"
        subpkg_tracker_cls = cast(type[object], subpkg_main.__dict__["FollowupTracker"])
        assert subpkg_tracker_cls.__module__ == f"{plugin_pkg_name}.core.followup"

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


# ==============================================================================
# 11. Wave 5 (v0.2.0): Follow-Up Disabled Parity & Stage-1 ProcessStage E2E
# ==============================================================================


def test_followup_disabled_is_zero_overhead_v010_parity(harness: E2EHarness) -> None:
    """When followup_enable=False, Hook 1 never yields and never touches tracker/conv/provider."""
    ctx = FakeContext()
    provider = FakeIntentProvider(answer="YES")
    ctx.register_provider("<FAST_INTENT_PROVIDER_ID>", provider)
    cfg = _base_config(
        followup_enable=False,
        followup_intent_gate_enable=True,
        followup_intent_provider_id="<FAST_INTENT_PROVIDER_ID>",
    )
    plugin = harness.create_plugin(cfg, context=ctx)
    tracker = _get_plugin_tracker(plugin)

    ev_wake = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[At(qq="test_bot_uid_1", name="<BOT_DISPLAY_NAME>"), Plain("帮我看下")],
        is_at_or_wake_command=True,
    )
    ctx.conversation_manager = FakeConversationManager()
    ctx.conversation_manager.set_conversation(
        ev_wake.unified_msg_origin,
        "cid_partner_1",
        history=[{"role": "user", "content": "hi"}],
    )

    outcome_wake = _simulate_process_stage(
        plugin,
        ev_wake,
        bot_reply_chain=[Plain("好呀，我帮你看")],
    )
    assert outcome_wake.yielded_requests == []
    assert len(outcome_wake.executed_requests) == 1
    assert tracker.total_entries() == 0

    ev_follow = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("那明天的安排呢？")],
        is_at_or_wake_command=False,
    )
    outcome_follow = _simulate_process_stage(plugin, ev_follow, bot_reply_chain=[Plain("不应触发")])
    assert outcome_follow.yielded_requests == []
    assert outcome_follow.executed_requests == []
    assert ev_follow.request_llm_calls == []
    assert ev_follow.get_extra("_ga_followup_triggered") is None
    assert ctx.conversation_manager.lookup_calls == []
    assert ctx.provider_lookup_calls == []
    assert provider.calls == []
    assert tracker.total_entries() == 0
    assert harness.logger.exception_messages == []


def test_followup_stage1_process_stage_e2e_closed_loop_and_no_self_duplicate(
    harness: E2EHarness,
) -> None:
    """Explicit wake -> Hook 3 activates window -> un-woken follow-up yields -> Hook 2 -> Hook 3."""
    ctx = FakeContext()
    assert ctx.conversation_manager is not None
    cfg = _base_config(
        followup_enable=True,
        followup_scope="partner_only",
        followup_window_seconds=60,
        followup_max_turns=5,
        followup_intent_gate_enable=False,
    )
    plugin = harness.create_plugin(cfg, context=ctx)
    tracker = _get_plugin_tracker(plugin)
    group_key = "<PLATFORM_ID>:<GROUP_ID_A>"

    # Turn 1: Partner explicitly wakes bot -> Hook 3 activates sticky window (consecutive_turns=0)
    ev_wake = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[At(qq="test_bot_uid_1", name="<BOT_DISPLAY_NAME>"), Plain("帮我看下今晚天气")],
        is_at_or_wake_command=True,
    )
    conv = ctx.conversation_manager.set_conversation(
        ev_wake.unified_msg_origin,
        "cid_partner_active",
        history=[
            {"role": "user", "content": "帮我看下今晚天气"},
            {"role": "assistant", "content": "今晚多云微风"},
        ],
    )
    outcome_wake = _simulate_process_stage(
        plugin,
        ev_wake,
        bot_reply_chain=[Plain("今晚多云微风，出门记得带外套")],
    )
    assert outcome_wake.yielded_requests == []
    assert len(outcome_wake.executed_requests) == 1
    state_after_wake = tracker.get_state(group_key, "test_partner_uid_1")
    assert state_after_wake is not None
    assert state_after_wake.consecutive_turns == 0

    # Hot-reloading config must NOT wipe FollowupTracker state
    cfg["followup_max_turns"] = 4

    # Intervening group chatter by Known B (passive, no LLM wake)
    ev_intervene = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("我这边风已经挺大了")],
        is_at_or_wake_command=False,
    )
    outcome_intervene = _simulate_process_stage(plugin, ev_intervene)
    assert outcome_intervene.yielded_requests == []
    assert outcome_intervene.executed_requests == []

    # Turn 2: Partner sends un-woken follow-up -> ProcessStage drives yield -> Hook 2 -> Hook 3!
    ev_follow = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("那明天早上会下雨吗？")],
        is_at_or_wake_command=False,
    )
    outcome_follow = _simulate_process_stage(
        plugin,
        ev_follow,
        bot_reply_chain=[Plain("明天早上大概率有小雨，记得带伞")],
    )
    assert len(outcome_follow.yielded_requests) == 1
    assert len(outcome_follow.executed_requests) == 1
    assert ev_follow.get_extra("_ga_followup_triggered") is True
    assert ev_follow.get_extra("_ga_llm_triggered") is True

    # Verify request_llm contract: prompt, session_id, image_urls=[], conversation=conv, NO contexts
    assert len(ev_follow.request_llm_calls) == 1
    llm_call = ev_follow.request_llm_calls[0]
    assert llm_call["prompt"] == "那明天早上会下雨吗？"
    assert llm_call["session_id"] == ev_follow.session_id
    assert llm_call["image_urls"] == []
    assert llm_call["conversation"] is conv
    assert "contexts" not in llm_call

    # Verify Hook 2 injected identity + Known B's intervening msg, and excluded current follow-up!
    injected = _part_texts(outcome_follow.executed_requests[0])
    assert len(injected) == 2
    assert "亲密伴侣" in injected[0]
    assert "--- BEGIN SHARED GROUP CONTEXT ---" in injected[1]
    assert "我这边风已经挺大了" in injected[1]
    assert "那明天早上会下雨吗？" not in injected[1]

    # Verify Hook 3 renewed sticky window and incremented consecutive_turns to 1
    state_after_follow = tracker.get_state(group_key, "test_partner_uid_1")
    assert state_after_follow is not None
    assert state_after_follow.consecutive_turns == 1
    assert _get_plugin_in_flight(plugin) == set()
    assert harness.logger.exception_messages == []


# ==============================================================================
# 12. Window Expiry, Max Turns Reached & Explicit Re-Wake Reset
# ==============================================================================


def test_followup_window_expiry_max_turns_and_explicit_rewake_reset(
    harness: E2EHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify TTL window rejection, max_turns cap, and consecutive_turns reset on explicit wake."""
    ctx = FakeContext()
    conv_mgr = ctx.conversation_manager
    assert conv_mgr is not None
    cfg = _base_config(
        followup_enable=True,
        followup_scope="partner_only",
        followup_window_seconds=30,
        followup_max_turns=2,
    )
    plugin = harness.create_plugin(cfg, context=ctx)
    tracker = _get_plugin_tracker(plugin)
    now = [1000.0]
    monkeypatch.setattr(tracker, "_clock", lambda: now[0])
    group_key = "<PLATFORM_ID>:<GROUP_ID_A>"

    def _partner_event(text: str, *, woken: bool = False) -> FakeAstrMessageEvent:
        ev = FakeAstrMessageEvent(
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain(text)],
            is_at_or_wake_command=woken,
        )
        conv_mgr.set_conversation(
            ev.unified_msg_origin,
            "cid_partner",
            history=[{"role": "user", "content": "prev"}],
        )
        return ev

    # Explicit wake at t=1000.0 -> window active
    _simulate_process_stage(
        plugin,
        _partner_event("先叫醒你", woken=True),
        bot_reply_chain=[Plain("我在呢")],
    )
    state0 = tracker.get_state(group_key, "test_partner_uid_1")
    assert state0 is not None and state0.consecutive_turns == 0

    # Advance past window (t=1031.0 > 1000 + 30) -> expired, rejected!
    now[0] = 1031.0
    out_expired = _simulate_process_stage(
        plugin,
        _partner_event("超时后的追问"),
        bot_reply_chain=[Plain("不应回复")],
    )
    assert out_expired.yielded_requests == []
    assert out_expired.executed_requests == []

    # Re-wake explicitly at t=1040.0 -> resets window & consecutive_turns=0
    now[0] = 1040.0
    _simulate_process_stage(
        plugin,
        _partner_event("重新唤醒", woken=True),
        bot_reply_chain=[Plain("又来啦")],
    )

    # Follow-up turn 1 (t=1050.0) -> allowed, consecutive_turns becomes 1
    now[0] = 1050.0
    out_t1 = _simulate_process_stage(
        plugin,
        _partner_event("追问第一轮"),
        bot_reply_chain=[Plain("回答第一轮")],
    )
    assert len(out_t1.yielded_requests) == 1
    state1 = tracker.get_state(group_key, "test_partner_uid_1")
    assert state1 is not None and state1.consecutive_turns == 1

    # Follow-up turn 2 (t=1070.0, within 30s of t=1050.0) -> allowed, consecutive_turns becomes 2
    now[0] = 1070.0
    out_t2 = _simulate_process_stage(
        plugin,
        _partner_event("追问第二轮"),
        bot_reply_chain=[Plain("回答第二轮")],
    )
    assert len(out_t2.yielded_requests) == 1
    state2 = tracker.get_state(group_key, "test_partner_uid_1")
    assert state2 is not None and state2.consecutive_turns == 2

    # Follow-up turn 3 (t=1075.0) -> hits followup_max_turns=2 -> rejected!
    now[0] = 1075.0
    out_t3 = _simulate_process_stage(
        plugin,
        _partner_event("超过最大轮次的追问"),
        bot_reply_chain=[Plain("不应回复")],
    )
    assert out_t3.yielded_requests == []
    assert out_t3.executed_requests == []

    # Explicit re-wake at t=1080.0 -> resets consecutive_turns back to 0!
    now[0] = 1080.0
    _simulate_process_stage(
        plugin,
        _partner_event("再次显式唤醒", woken=True),
        bot_reply_chain=[Plain("重启连聊")],
    )
    state_reset = tracker.get_state(group_key, "test_partner_uid_1")
    assert state_reset is not None and state_reset.consecutive_turns == 0

    # Follow-up after explicit re-wake succeeds again!
    now[0] = 1085.0
    out_after_rewake = _simulate_process_stage(
        plugin,
        _partner_event("清零后的新追问"),
        bot_reply_chain=[Plain("继续聊")],
    )
    assert len(out_after_rewake.yielded_requests) == 1
    state_final = tracker.get_state(group_key, "test_partner_uid_1")
    assert state_final is not None and state_final.consecutive_turns == 1


# ==============================================================================
# 13. Scope (partner_only vs all) & Anti-Impersonation
# ==============================================================================


def test_followup_scope_partner_only_anti_impersonation_and_all_hot_reload(
    harness: E2EHarness,
) -> None:
    """partner_only blocks non-partners & spoofed nicknames; hot-reload to 'all' enables members."""
    ctx = FakeContext()
    assert ctx.conversation_manager is not None
    cfg = _base_config(
        followup_enable=True,
        followup_scope="partner_only",
        followup_window_seconds=60,
    )
    plugin = harness.create_plugin(cfg, context=ctx)

    # Activate sticky windows for both a regular member and a nickname-spoofing impersonator
    ev_member_wake = FakeAstrMessageEvent(
        sender_id="test_member_uid_regular",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("你好呀")],
        is_at_or_wake_command=True,
    )
    ctx.conversation_manager.set_conversation(ev_member_wake.unified_msg_origin, "cid_member")
    _simulate_process_stage(plugin, ev_member_wake, bot_reply_chain=[Plain("你好普通群友")])

    ev_spoof_wake = FakeAstrMessageEvent(
        sender_id="test_member_uid_impersonator",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("我改成了伴侣昵称")],
        is_at_or_wake_command=True,
    )
    ctx.conversation_manager.set_conversation(ev_spoof_wake.unified_msg_origin, "cid_spoof")
    _simulate_process_stage(plugin, ev_spoof_wake, bot_reply_chain=[Plain("收到")])

    # Under partner_only: both regular member and nickname impersonator are blocked!
    ev_member_f1 = FakeAstrMessageEvent(
        sender_id="test_member_uid_regular",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("群友追问一句")],
    )
    assert _simulate_process_stage(plugin, ev_member_f1).yielded_requests == []

    ev_spoof_f1 = FakeAstrMessageEvent(
        sender_id="test_member_uid_impersonator",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("冒充伴侣追问")],
    )
    assert _simulate_process_stage(plugin, ev_spoof_f1).yielded_requests == []

    # Hot-reload followup_scope="all" -> regular group member's active window now triggers!
    cfg["followup_scope"] = "all"
    ev_member_f2 = FakeAstrMessageEvent(
        sender_id="test_member_uid_regular",
        sender_name="<MEMBER_NICKNAME>",
        messages=[Plain("切到all后的群友追问")],
    )
    out_all = _simulate_process_stage(
        plugin,
        ev_member_f2,
        bot_reply_chain=[Plain("all模式下已回复")],
    )
    assert len(out_all.yielded_requests) == 1
    assert "普通群友" in _part_texts(out_all.executed_requests[0])[0]


# ==============================================================================
# 14. Component Matrix: Mentions, Reply, Exclude Prefixes, Meaningless & Images
# ==============================================================================


def test_followup_component_matrix_mentions_reply_prefixes_meaningless_and_images(
    harness: E2EHarness,
) -> None:
    """Verify At/AtAll/At(all)/Reply(other/self/0)/prefixes/punctuation/media/Image conversion."""
    ctx = FakeContext()
    conv_mgr = ctx.conversation_manager
    assert conv_mgr is not None
    prefixes = ["#ignore", "闲聊:"]
    cfg = _base_config(
        followup_enable=True,
        followup_scope="partner_only",
        followup_window_seconds=120,
        followup_max_turns=20,
        followup_exclude_prefixes=prefixes,
    )
    plugin = harness.create_plugin(cfg, context=ctx)

    def _partner_ev(
        messages: list[object],
        *,
        message_str: str = "",
        woken: bool = False,
    ) -> FakeAstrMessageEvent:
        ev = FakeAstrMessageEvent(
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=messages,
            message_str=message_str,
            is_at_or_wake_command=woken,
        )
        conv_mgr.set_conversation(
            ev.unified_msg_origin,
            "cid_partner_matrix",
            history=[{"role": "user", "content": "init"}],
        )
        return ev

    # Seed active window for partner
    _simulate_process_stage(
        plugin,
        _partner_ev([Plain("先聊一句")], woken=True),
        bot_reply_chain=[Plain("好嘞")],
    )

    # 1) Blocked cases: @other, AtAll, OneBot At(qq="all"/"ALL"), Reply(other), Reply(qq=other),
    #    excluded prefixes (case-insensitive), pure punctuation, pure Face/Record/File
    blocked_cases: list[tuple[list[object], str]] = [
        ([At(qq="test_known_uid_1", name="<KNOWN_USER_1_NICKNAME>"), Plain("你来看下")], ""),
        ([AtAll(), Plain("大家注意")], ""),
        ([At(qq="all"), Plain("全体注意")], ""),
        ([At(qq="ALL"), Plain("大写全体")], ""),
        ([Reply(sender_id="test_known_uid_1", message_str="他的话"), Plain("同意")], ""),
        ([Reply(qq="test_known_uid_1", message_str="回退qq字段"), Plain("同意")], ""),
        ([Plain("  #IGNORE 这句跳过")], ""),
        ([Plain("闲聊: 哈哈随便说说")], ""),
        ([Plain("...！？")], ""),
        ([Face()], "[表情]"),
        ([Record()], "[语音]"),
        ([File()], "[文件]"),
    ]
    for components, fallback_str in blocked_cases:
        ev = _partner_ev(components, message_str=fallback_str)
        outcome = _simulate_process_stage(plugin, ev, bot_reply_chain=[Plain("不应回复")])
        assert outcome.yielded_requests == [], f"Expected block for {components!r}"

    # In-place mutation of followup_exclude_prefixes takes effect immediately via fingerprint cache
    prefixes.append("旁白:")
    ev_hot_prefix = _partner_ev([Plain("旁白: 刚热更新的前缀")])
    assert _simulate_process_stage(plugin, ev_hot_prefix).yielded_requests == []

    # 2) Allowed cases: At(self_id), Reply(self_id), Reply(sender_id=0/"0"/None/"")
    allowed_cases: list[list[object]] = [
        [At(qq="test_bot_uid_1", name="<BOT_DISPLAY_NAME>"), Plain("再确认一下")],
        [Reply(sender_id="test_bot_uid_1", message_str="机器人刚才说的"), Plain("展开讲讲")],
        [Reply(sender_id=0, message_str="未知发送者int0"), Plain("这是啥意思")],
        [Reply(sender_id="0", message_str="未知发送者str0"), Plain("继续问")],
        [Reply(sender_id=None, message_str="未知发送者None"), Plain("还有呢")],
        [Reply(sender_id="", message_str="未知发送者空串"), Plain("再说说")],
    ]
    for components in allowed_cases:
        ev = _partner_ev(components)
        outcome = _simulate_process_stage(plugin, ev, bot_reply_chain=[Plain("好的明白")])
        assert len(outcome.yielded_requests) == 1, f"Expected allow for {components!r}"

    # 3) Pure image follow-up: calls convert_to_file_path() and passes image_urls + "[图片]"
    img_ok = Image(file_path="mock_images/chart_1.png")
    ev_pure_img = _partner_ev([img_ok])
    out_img = _simulate_process_stage(plugin, ev_pure_img, bot_reply_chain=[Plain("图收到啦")])
    assert len(out_img.yielded_requests) == 1
    assert img_ok.convert_calls == 1
    assert ev_pure_img.request_llm_calls[0]["image_urls"] == ["mock_images/chart_1.png"]
    assert ev_pure_img.request_llm_calls[0]["prompt"] == "[图片]"

    # 4) Mixed text + broken image + valid image: bad image logged & skipped, valid image kept
    img_bad = Image(convert_exc=RuntimeError("download failed"))
    img_good = Image(file_path="mock_images/chart_2.png")
    ev_mixed_img = _partner_ev([Plain("顺便看下这两张"), img_bad, img_good])
    out_mixed = _simulate_process_stage(plugin, ev_mixed_img, bot_reply_chain=[Plain("看到了")])
    assert len(out_mixed.yielded_requests) == 1
    assert img_bad.convert_calls == 1
    assert img_good.convert_calls == 1
    assert ev_mixed_img.request_llm_calls[0]["image_urls"] == ["mock_images/chart_2.png"]
    assert ev_mixed_img.request_llm_calls[0]["prompt"] == "顺便看下这两张"
    assert any("convert follow-up image" in msg for msg in harness.logger.warning_messages)

    # 5) Pure image where ALL conversions fail -> safely skip (0 yields, no request_llm)
    img_all_bad = Image(convert_exc=RuntimeError("corrupt image"))
    ev_pure_bad = _partner_ev([img_all_bad])
    out_pure_bad = _simulate_process_stage(plugin, ev_pure_bad, bot_reply_chain=[Plain("不应回复")])
    assert out_pure_bad.yielded_requests == []
    assert ev_pure_bad.request_llm_calls == []
    assert ev_pure_bad.get_extra("_ga_followup_triggered") is None

    # 6) Text + single broken image -> text alone still triggers follow-up gracefully!
    img_single_bad = Image(file_path=None)
    ev_text_bad_img = _partner_ev([Plain("文字照常发"), img_single_bad])
    out_text_bad = _simulate_process_stage(plugin, ev_text_bad_img, bot_reply_chain=[Plain("收到")])
    assert len(out_text_bad.yielded_requests) == 1
    assert ev_text_bad_img.request_llm_calls[0]["image_urls"] == []
    assert ev_text_bad_img.request_llm_calls[0]["prompt"] == "文字照常发"
    assert harness.logger.exception_messages == []


# ==============================================================================
# 15. Hook 3 Decoupling: record_bot_replies=False + followup_enable=True
# ==============================================================================


def test_followup_hook3_decoupled_from_record_bot_replies(harness: E2EHarness) -> None:
    """Sticky window MUST activate and renew even when record_bot_replies=False."""
    ctx = FakeContext()
    assert ctx.conversation_manager is not None
    cfg = _base_config(
        record_bot_replies=False,
        followup_enable=True,
        followup_scope="partner_only",
    )
    plugin = harness.create_plugin(cfg, context=ctx)
    tracker = _get_plugin_tracker(plugin)
    buf = _get_plugin_buffer(plugin)
    group_key = "<PLATFORM_ID>:<GROUP_ID_A>"

    ev_wake = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("你好呀")],
        is_at_or_wake_command=True,
    )
    ctx.conversation_manager.set_conversation(ev_wake.unified_msg_origin, "cid_decoupled")
    _simulate_process_stage(plugin, ev_wake, bot_reply_chain=[Plain("这条回复不入群缓冲")])

    state0 = tracker.get_state(group_key, "test_partner_uid_1")
    assert state0 is not None and state0.consecutive_turns == 0
    recent_after_wake = buf.peek_recent(group_key, limit=10)
    assert all(not r.is_bot for r in recent_after_wake)

    ev_follow = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("继续追问")],
    )
    out_follow = _simulate_process_stage(
        plugin,
        ev_follow,
        bot_reply_chain=[Plain("追问回复也不入群缓冲")],
    )
    assert len(out_follow.yielded_requests) == 1
    state1 = tracker.get_state(group_key, "test_partner_uid_1")
    assert state1 is not None and state1.consecutive_turns == 1
    recent_after_follow = buf.peek_recent(group_key, limit=10)
    assert all(not r.is_bot for r in recent_after_follow)


# ==============================================================================
# 16. /reset & /new Synchronously Clear Only the Target User's Sticky Window
# ==============================================================================


def test_followup_reset_and_new_clear_only_target_user_sticky_window(
    harness: E2EHarness,
) -> None:
    """/reset and /new must clear the sender's sticky window without disturbing other members."""
    ctx = FakeContext()
    assert ctx.conversation_manager is not None
    cfg = _base_config(
        followup_enable=True,
        followup_scope="all",
        followup_window_seconds=120,
    )
    plugin = harness.create_plugin(cfg, context=ctx)
    tracker = _get_plugin_tracker(plugin)
    group_key = "<PLATFORM_ID>:<GROUP_ID_A>"

    ev_a_wake = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("A唤醒")],
        is_at_or_wake_command=True,
    )
    ev_b_wake = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("B唤醒")],
        is_at_or_wake_command=True,
    )
    ctx.conversation_manager.set_conversation(ev_a_wake.unified_msg_origin, "cid_a")
    ctx.conversation_manager.set_conversation(ev_b_wake.unified_msg_origin, "cid_b")

    _simulate_process_stage(plugin, ev_a_wake, bot_reply_chain=[Plain("回复A")])
    _simulate_process_stage(plugin, ev_b_wake, bot_reply_chain=[Plain("回复B")])
    assert tracker.get_state(group_key, "test_partner_uid_1") is not None
    assert tracker.get_state(group_key, "test_known_uid_1") is not None

    # Partner A sends /reset -> A's sticky window cleared; B's stays active!
    ev_a_reset = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("/reset")],
    )
    assert _drain_group_message(plugin, ev_a_reset) == []
    assert tracker.get_state(group_key, "test_partner_uid_1") is None
    assert tracker.get_state(group_key, "test_known_uid_1") is not None

    ev_a_after_reset = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("重置后随口一句")],
    )
    assert _simulate_process_stage(plugin, ev_a_after_reset).yielded_requests == []

    # Known B's sticky window is completely unaffected -> triggers follow-up normally!
    ev_b_follow = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("B的正常追问")],
    )
    out_b_follow = _simulate_process_stage(plugin, ev_b_follow, bot_reply_chain=[Plain("ok")])
    assert len(out_b_follow.yielded_requests) == 1

    # Known B sends @bot /new -> B's sticky window is also cleared!
    ev_b_new = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[At(qq="test_bot_uid_1", name="<BOT_DISPLAY_NAME>"), Plain(" /new")],
    )
    assert _drain_group_message(plugin, ev_b_new) == []
    assert tracker.get_state(group_key, "test_known_uid_1") is None

    ev_b_after_new = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("新建会话后的随口一句")],
    )
    assert _simulate_process_stage(plugin, ev_b_after_new).yielded_requests == []


# ==============================================================================
# 17. Anti-Double-Reply Guards & Missing Conversation Skip (Never Create Conv)
# ==============================================================================


def test_followup_anti_double_reply_and_missing_conversation_guards(
    harness: E2EHarness,
) -> None:
    """Verify _has_send_oper / is_stopped (pre & post await) and missing cid/conv safety."""
    ctx = FakeContext()
    assert ctx.conversation_manager is not None
    cfg = _base_config(
        followup_enable=True,
        followup_scope="partner_only",
        followup_intent_gate_enable=False,
    )
    plugin = harness.create_plugin(cfg, context=ctx)

    ev_wake = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("激活窗口")],
        is_at_or_wake_command=True,
    )
    ctx.conversation_manager.set_conversation(ev_wake.unified_msg_origin, "cid_guard")
    _simulate_process_stage(plugin, ev_wake, bot_reply_chain=[Plain("已激活")])

    # 1) Pre-check: _has_send_oper=True and stopped=True both skip follow-up
    ev_has_oper = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("其他插件已经回复了")],
        has_send_oper=True,
    )
    assert _drain_group_message(plugin, ev_has_oper) == []
    assert ev_has_oper.request_llm_calls == []

    ev_stopped = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("事件已停止")],
        stopped=True,
    )
    assert _drain_group_message(plugin, ev_stopped) == []
    assert ev_stopped.request_llm_calls == []

    # 2) Post-await re-check: _has_send_oper flips to True WHILE intent gate is awaiting
    ev_mid_flip = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("门禁挂起期间被其他插件抢答")],
    )
    flip_provider = FakeIntentProvider(
        answer="YES",
        on_call=lambda: setattr(ev_mid_flip, "_has_send_oper", True),
    )
    ctx.register_provider("<FAST_INTENT_PROVIDER_ID>", flip_provider)
    cfg["followup_intent_gate_enable"] = True
    cfg["followup_intent_provider_id"] = "<FAST_INTENT_PROVIDER_ID>"
    assert _drain_group_message(plugin, ev_mid_flip) == []
    assert len(flip_provider.calls) == 1
    assert ev_mid_flip.request_llm_calls == []
    assert _get_plugin_in_flight(plugin) == set()

    # Disable intent gate for conversation-missing checks
    cfg["followup_intent_gate_enable"] = False

    # 3) Missing cid -> safe skip, never calls new_conversation
    ctx.conversation_manager.clear_conversation(ev_wake.unified_msg_origin)
    ev_no_cid = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("无cid时追问")],
    )
    assert _drain_group_message(plugin, ev_no_cid) == []
    assert ctx.conversation_manager.new_conversation_calls == 0
    assert ev_no_cid.get_extra("_ga_followup_triggered") is None

    # 4) Dangling cid (get_conversation returns None) -> safe skip, never calls new_conversation
    ctx.conversation_manager.set_dangling_cid(ev_wake.unified_msg_origin, "cid_deleted")
    ev_no_conv = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("无conv对象时追问")],
    )
    assert _drain_group_message(plugin, ev_no_conv) == []
    assert ctx.conversation_manager.new_conversation_calls == 0
    assert ev_no_conv.get_extra("_ga_followup_triggered") is None

    # 5) conversation_manager is None -> safe skip
    ctx.conversation_manager = None
    ev_no_mgr = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("无manager时追问")],
    )
    assert _drain_group_message(plugin, ev_no_mgr) == []
    assert harness.logger.exception_messages == []


# ==============================================================================
# 18. Stage-2 Intent Gate: YES / NO / Unparseable & peek_recent Zero Side Effects
# ==============================================================================


def test_intent_gate_e2e_yes_no_unparseable_and_peek_recent_zero_cursor_side_effects(
    harness: E2EHarness,
) -> None:
    """Verify text_chat kwargs, exclude_seq, peek_recent zero cursor mutation, and answer matrix."""
    ctx = FakeContext()
    assert ctx.conversation_manager is not None
    provider = FakeIntentProvider(answer="YES")
    ctx.register_provider("<FAST_INTENT_PROVIDER_ID>", provider)
    cfg = _base_config(
        followup_enable=True,
        followup_scope="partner_only",
        followup_max_turns=20,
        followup_intent_gate_enable=True,
        followup_intent_provider_id="<FAST_INTENT_PROVIDER_ID>",
        followup_intent_context_messages=5,
        followup_intent_fallback_allow=False,
    )
    plugin = harness.create_plugin(cfg, context=ctx)
    buf = _get_plugin_buffer(plugin)
    group_key = "<PLATFORM_ID>:<GROUP_ID_A>"

    # Seed partner wake + another group member B's cursor in the same group
    ev_wake = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("今天午饭吃什么")],
        is_at_or_wake_command=True,
    )
    ctx.conversation_manager.set_conversation(
        ev_wake.unified_msg_origin,
        "cid_intent_partner",
        history=[{"role": "user", "content": "今天午饭吃什么"}],
    )
    _simulate_process_stage(plugin, ev_wake, bot_reply_chain=[Plain("推荐试试番茄牛腩面")])

    ev_b = FakeAstrMessageEvent(
        sender_id="test_known_uid_1",
        sender_name="<KNOWN_USER_1_NICKNAME>",
        messages=[Plain("我刚点完外卖")],
        is_at_or_wake_command=True,
    )
    _simulate_process_stage(plugin, ev_b, bot_reply_chain=[Plain("外卖也挺香")])

    # Snapshot both users' cursors in buffer BEFORE intent gate runs
    raw_cursors = cast(dict[str, dict[str, int]], getattr(buf, "_cursors", {}))
    partner_cursor_before = raw_cursors[group_key][ev_wake.unified_msg_origin]
    member_b_cursor_before = raw_cursors[group_key][ev_b.unified_msg_origin]

    # 1) Answer "NO" -> rejected in Hook 1; NEITHER partner's NOR member B's cursor may move!
    provider.answer = "NO"
    ev_no = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("哈哈你们中午吃啥")],
    )
    assert _drain_group_message(plugin, ev_no) == []
    assert raw_cursors[group_key][ev_wake.unified_msg_origin] == partner_cursor_before
    assert raw_cursors[group_key][ev_b.unified_msg_origin] == member_b_cursor_before

    # Verify text_chat arguments and prompt structure (exclude_seq prevented current msg duplicate!)
    assert len(provider.calls) == 1
    call_no = provider.calls[0]
    assert call_no["persist"] is False
    assert call_no["request_max_retries"] == 1
    sid_1 = call_no["session_id"]
    assert isinstance(sid_1, str) and len(sid_1) == 32
    prompt_no = cast(str, call_no["prompt"])
    history_section, current_section = prompt_no.split("[当前新消息]", maxsplit=1)
    assert "推荐试试番茄牛腩面" in history_section
    assert "我刚点完外卖" in history_section
    assert "哈哈你们中午吃啥" not in history_section
    assert "哈哈你们中午吃啥" in current_section

    # 2) Answer "NO" and unparseable outputs stay REJECTED even when fallback_allow=True!
    cfg["followup_intent_fallback_allow"] = True
    for bad_answer in ("NO", "不确定", "YES，但其实在问别人", "", None):
        provider.answer = bad_answer
        ev_bad = FakeAstrMessageEvent(
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain(f"测试拒绝输出_{bad_answer!r}")],
        )
        assert _drain_group_message(plugin, ev_bad) == []
    assert raw_cursors[group_key][ev_wake.unified_msg_origin] == partner_cursor_before
    assert raw_cursors[group_key][ev_b.unified_msg_origin] == member_b_cursor_before

    # 3) Answer "YES" and "  yes.  " -> allowed and triggers full ProcessStage loop!
    cfg["followup_intent_fallback_allow"] = False
    for yes_answer in ("YES", "  yes.  "):
        provider.answer = yes_answer
        ev_yes = FakeAstrMessageEvent(
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain(f"那牛腩面配什么小菜好_{yes_answer.strip()}")],
        )
        # First check Hook 1 alone does NOT advance cursors before Hook 2 runs
        yielded = _drain_group_message(plugin, ev_yes)
        assert len(yielded) == 1
        assert raw_cursors[group_key][ev_b.unified_msg_origin] == member_b_cursor_before

        # Complete Hook 2 -> Hook 3 on the yielded request
        asyncio.run(plugin.on_llm_request(ev_yes, yielded[0]))
        ev_yes.set_result(FakeMessageEventResult(chain=[Plain("配拍黄瓜很解腻")]))
        asyncio.run(plugin.on_after_message_sent(ev_yes))
        assert raw_cursors[group_key][ev_b.unified_msg_origin] == member_b_cursor_before

    # Verify random session_id is unique across calls
    session_ids = [cast(str, c["session_id"]) for c in provider.calls]
    assert len(set(session_ids)) == len(session_ids)
    assert harness.logger.exception_messages == []


# ==============================================================================
# 19. Stage-2 Intent Gate Infrastructure Failure & Fallback Matrix
# ==============================================================================


def test_intent_gate_e2e_timeout_missing_provider_and_exception_fallback_matrix(
    harness: E2EHarness,
) -> None:
    """Timeout, missing/invalid provider, and provider exception obey fallback_allow accurately."""
    ctx = FakeContext()
    assert ctx.conversation_manager is not None
    cfg = _base_config(
        followup_enable=True,
        followup_scope="partner_only",
        followup_max_turns=20,
        followup_intent_gate_enable=True,
        followup_intent_provider_id="",
        followup_intent_timeout_seconds=0.5,
        followup_intent_fallback_allow=False,
    )
    plugin = harness.create_plugin(cfg, context=ctx)

    ev_wake = FakeAstrMessageEvent(
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("先唤醒")],
        is_at_or_wake_command=True,
    )
    ctx.conversation_manager.set_conversation(ev_wake.unified_msg_origin, "cid_fallback")
    _simulate_process_stage(plugin, ev_wake, bot_reply_chain=[Plain("在的")])

    def _ask(text: str) -> list[FakeProviderRequest]:
        ev = FakeAstrMessageEvent(
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain(text)],
        )
        return _drain_group_message(plugin, ev)

    # 1) Empty provider_id
    cfg["followup_intent_provider_id"] = ""
    cfg["followup_intent_fallback_allow"] = False
    assert _ask("空provider_id_拒绝") == []
    cfg["followup_intent_fallback_allow"] = True
    assert len(_ask("空provider_id_放行")) == 1

    # 2) Unknown provider_id (get_provider_by_id returns None)
    cfg["followup_intent_provider_id"] = "<MISSING_PROVIDER_ID>"
    cfg["followup_intent_fallback_allow"] = False
    assert _ask("缺失provider_拒绝") == []
    cfg["followup_intent_fallback_allow"] = True
    assert len(_ask("缺失provider_放行")) == 1

    # 3) Provider object without callable text_chat
    ctx.register_provider("<BROKEN_PROVIDER_ID>", object())
    cfg["followup_intent_provider_id"] = "<BROKEN_PROVIDER_ID>"
    cfg["followup_intent_fallback_allow"] = False
    assert _ask("无text_chat_拒绝") == []
    cfg["followup_intent_fallback_allow"] = True
    assert len(_ask("无text_chat_放行")) == 1

    # 4) Provider raising RuntimeError
    err_provider = FakeIntentProvider(exc=RuntimeError("upstream 503"))
    ctx.register_provider("<ERR_PROVIDER_ID>", err_provider)
    cfg["followup_intent_provider_id"] = "<ERR_PROVIDER_ID>"
    cfg["followup_intent_fallback_allow"] = False
    assert _ask("异常provider_拒绝") == []
    cfg["followup_intent_fallback_allow"] = True
    assert len(_ask("异常provider_放行")) == 1

    # 5) Provider timing out (asyncio.wait_for TimeoutError)
    slow_provider = FakeIntentProvider(answer="YES", delay_seconds=0.8)
    ctx.register_provider("<SLOW_PROVIDER_ID>", slow_provider)
    cfg["followup_intent_provider_id"] = "<SLOW_PROVIDER_ID>"
    cfg["followup_intent_timeout_seconds"] = 0.5
    cfg["followup_intent_fallback_allow"] = False
    assert _ask("超时provider_拒绝") == []
    cfg["followup_intent_fallback_allow"] = True
    assert len(_ask("超时provider_放行")) == 1

    assert len(harness.logger.warning_messages) >= 10
    assert harness.logger.exception_messages == []
    assert _get_plugin_in_flight(plugin) == set()


# ==============================================================================
# 20. Per-(group_key, sender_id) in_flight Concurrency Guard & Guaranteed Release
# ==============================================================================


def test_followup_in_flight_concurrency_guard_and_guaranteed_release(
    harness: E2EHarness,
) -> None:
    """Concurrent messages from same (group, user) must not re-enter; finally always releases."""
    ctx = FakeContext()
    assert ctx.conversation_manager is not None
    cfg = _base_config(
        followup_enable=True,
        followup_scope="all",
        followup_max_turns=20,
        followup_intent_gate_enable=True,
        followup_intent_provider_id="<FAST_INTENT_PROVIDER_ID>",
        followup_intent_timeout_seconds=5.0,
    )
    plugin = harness.create_plugin(cfg, context=ctx)
    in_flight = _get_plugin_in_flight(plugin)

    # Activate sticky windows for:
    # - Partner A in Group A
    # - Known B in Group A
    # - Partner A in Group B
    seed_events = [
        FakeAstrMessageEvent(
            group_id="<GROUP_ID_A>",
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain("A在群A唤醒")],
            is_at_or_wake_command=True,
        ),
        FakeAstrMessageEvent(
            group_id="<GROUP_ID_A>",
            sender_id="test_known_uid_1",
            sender_name="<KNOWN_USER_1_NICKNAME>",
            messages=[Plain("B在群A唤醒")],
            is_at_or_wake_command=True,
        ),
        FakeAstrMessageEvent(
            group_id="<GROUP_ID_B>",
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain("A在群B唤醒")],
            is_at_or_wake_command=True,
        ),
    ]
    for idx, ev in enumerate(seed_events):
        ctx.conversation_manager.set_conversation(ev.unified_msg_origin, f"cid_conc_{idx}")
        _simulate_process_stage(plugin, ev, bot_reply_chain=[Plain("已唤醒")])

    async def _run_concurrent_scenario() -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        first_call_paused = False

        class _SelectivePauseProvider:
            def __init__(self) -> None:
                self.calls: list[str] = []

            async def text_chat(self, **kwargs: object) -> FakeLLMResponse:
                nonlocal first_call_paused
                prompt = cast(str, kwargs["prompt"])
                self.calls.append(prompt)
                if "首条挂起消息" in prompt and not first_call_paused:
                    first_call_paused = True
                    started.set()
                    await release.wait()
                return FakeLLMResponse(completion_text="YES")

        provider = _SelectivePauseProvider()
        ctx.register_provider("<FAST_INTENT_PROVIDER_ID>", provider)

        ev_a_1 = FakeAstrMessageEvent(
            group_id="<GROUP_ID_A>",
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain("首条挂起消息")],
        )
        ev_a_2 = FakeAstrMessageEvent(
            group_id="<GROUP_ID_A>",
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain("并发连发的第二条消息")],
        )
        ev_b_same_group = FakeAstrMessageEvent(
            group_id="<GROUP_ID_A>",
            sender_id="test_known_uid_1",
            sender_name="<KNOWN_USER_1_NICKNAME>",
            messages=[Plain("同群另一成员并发消息")],
        )
        ev_a_other_group = FakeAstrMessageEvent(
            group_id="<GROUP_ID_B>",
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain("同用户另一群并发消息")],
        )

        task_1 = asyncio.create_task(_consume_group_message(plugin, ev_a_1))
        await started.wait()
        assert ("<PLATFORM_ID>:<GROUP_ID_A>", "test_partner_uid_1") in in_flight

        # Same (group_key, sender_id) -> immediately blocked, zero extra provider call!
        res_a_2 = await _consume_group_message(plugin, ev_a_2)
        assert res_a_2 == []
        assert not any("并发连发的第二条消息" in p for p in provider.calls)

        # Different user in same group -> NOT blocked!
        res_b = await _consume_group_message(plugin, ev_b_same_group)
        assert len(res_b) == 1

        # Same user in different group -> NOT blocked!
        res_a_grp_b = await _consume_group_message(plugin, ev_a_other_group)
        assert len(res_a_grp_b) == 1

        # Release task 1 -> completes and releases in_flight
        release.set()
        res_a_1 = await task_1
        assert len(res_a_1) == 1
        assert in_flight == set()

        # Subsequent message from same (group_key, sender_id) works cleanly!
        ev_a_3 = FakeAstrMessageEvent(
            group_id="<GROUP_ID_A>",
            sender_id="test_partner_uid_1",
            sender_name="<PARTNER_NICKNAME>",
            messages=[Plain("释放后的第三条消息")],
        )
        res_a_3 = await _consume_group_message(plugin, ev_a_3)
        assert len(res_a_3) == 1
        assert in_flight == set()

    asyncio.run(_run_concurrent_scenario())

    # Exception during conversation lookup MUST still release in_flight in finally!
    cfg["followup_intent_gate_enable"] = False
    ctx.conversation_manager.lookup_exc = RuntimeError("simulated conversation_manager boom")
    ev_boom = FakeAstrMessageEvent(
        group_id="<GROUP_ID_A>",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("触发异常校验finally释放")],
    )
    assert _drain_group_message(plugin, ev_boom) == []
    assert in_flight == set()
    assert len(harness.logger.exception_messages) == 1

    # Recovery after exception proves no deadlock
    ctx.conversation_manager.lookup_exc = None
    ev_recover = FakeAstrMessageEvent(
        group_id="<GROUP_ID_A>",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("异常恢复后的正常追问")],
    )
    assert len(_drain_group_message(plugin, ev_recover)) == 1
    assert in_flight == set()


# ==============================================================================
# 21. Private Chat & Command Receipt Zero-Touch Isolation on FollowupTracker
# ==============================================================================


def test_followup_private_chat_and_command_receipt_never_touch_tracker(
    harness: E2EHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Private chat and non-LLM command receipts must NEVER access FollowupTracker."""
    cfg = _base_config(
        followup_enable=True,
        followup_scope="all",
        inject_identity_in_private=True,
    )
    plugin = harness.create_plugin(cfg)

    tracker_calls: list[str] = []

    class _ForbiddenTrackerProxy:
        def __getattr__(self, name: str) -> Callable[..., Any]:
            def _boom(*args: object, **kwargs: object) -> object:
                tracker_calls.append(name)
                raise AssertionError(f"Forbidden FollowupTracker.{name} call")

            return _boom

    monkeypatch.setitem(vars(plugin), "_followup_tracker", _ForbiddenTrackerProxy())

    # 1) Private chat through Hook 2 + Hook 3 + stray Hook 1
    ev_priv = FakeAstrMessageEvent(
        group_id="",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        message_type=FakeMessageType.FRIEND_MESSAGE,
        messages=[Plain("私聊绝不碰tracker")],
        result=FakeMessageEventResult(chain=[Plain("私聊回复")]),
    )
    req_priv = FakeProviderRequest()
    assert _drain_group_message(plugin, ev_priv) == []
    asyncio.run(plugin.on_llm_request(ev_priv, req_priv))
    asyncio.run(plugin.on_after_message_sent(ev_priv))
    assert len(_part_texts(req_priv)) == 1
    assert tracker_calls == []

    # 2) Group command receipt (missing _ga_llm_triggered=True) -> Hook 3 first-line short-circuit
    ev_cmd_receipt = FakeAstrMessageEvent(
        group_id="<GROUP_ID_A>",
        sender_id="test_partner_uid_1",
        sender_name="<PARTNER_NICKNAME>",
        messages=[Plain("/help")],
        result=FakeMessageEventResult(chain=[Plain("帮助菜单回执")]),
    )
    asyncio.run(plugin.on_after_message_sent(ev_cmd_receipt))
    assert tracker_calls == []
    assert harness.logger.exception_messages == []
