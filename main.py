"""AstrBot v4.30.5 host adapter and composition root for astrbot_plugin_group_awareness (Layer 4).

This module is the sole entry point permitted to import ``astrbot.*`` interfaces.
All domain logic (config parsing, identity resolution, shared ring buffer, follow-up
rules/intent gate, message normalization, and prompt assembly) is delegated to ``core/``.
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.event.filter import EventMessageType
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star
from astrbot.core.agent.message import TextPart
from astrbot.core.platform.message_type import MessageType

if __package__:
    from .core.buffer import GroupRingBuffer
    from .core.config import ConfigSnapshotCache, is_group_enabled
    from .core.followup import (
        FollowupTracker,
        build_intent_gate_prompt,
        evaluate_followup_candidate,
        is_meaningless_text,
        parse_intent_gate_answer,
    )
    from .core.formatter import MessageFormatter
    from .core.identity import IdentityResolver
    from .core.models import (
        FollowupCandidateInput,
        PluginSettings,
        PromptBlocks,
        SenderIdentity,
        make_group_key,
    )
    from .core.prompt_builder import PromptBuilder
else:
    from core.buffer import GroupRingBuffer
    from core.config import ConfigSnapshotCache, is_group_enabled
    from core.followup import (
        FollowupTracker,
        build_intent_gate_prompt,
        evaluate_followup_candidate,
        is_meaningless_text,
        parse_intent_gate_answer,
    )
    from core.formatter import MessageFormatter
    from core.identity import IdentityResolver
    from core.models import (
        FollowupCandidateInput,
        PluginSettings,
        PromptBlocks,
        SenderIdentity,
        make_group_key,
    )
    from core.prompt_builder import PromptBuilder

_EXTRA_RECORD_SEQ: Final[str] = "_ga_record_seq"
_EXTRA_LLM_TRIGGERED: Final[str] = "_ga_llm_triggered"
_EXTRA_FOLLOWUP_TRIGGERED: Final[str] = "_ga_followup_triggered"
_EXTRA_HANDLERS_PARSED_PARAMS: Final[str] = "handlers_parsed_params"


@dataclass(frozen=True, slots=True)
class _CompiledRuntime:
    """Immutable compiled runtime snapshot pairing settings with its identity resolver."""

    settings: PluginSettings
    identity_resolver: IdentityResolver


@dataclass(frozen=True, slots=True)
class _FollowupSignals:
    """Host-extracted message signals for Stage-1 follow-up evaluation."""

    plain_text: str
    image_comps: tuple[object, ...]
    mentions_other: bool
    mentions_all: bool
    reply_to_other: bool


def _safe_str(value: object) -> str:
    """Convert an optional host value into a stripped string without raising."""
    if isinstance(value, str):
        return value.strip()
    if value is None or isinstance(value, bool):
        return ""
    return str(value).strip()


def _is_group_message_type(event: AstrMessageEvent) -> bool:
    """Return True when the event reports ``MessageType.GROUP_MESSAGE`` (or omits type)."""
    get_msg_type = getattr(event, "get_message_type", None)
    if not callable(get_msg_type):
        return True
    msg_type = get_msg_type()
    return msg_type is None or msg_type == MessageType.GROUP_MESSAGE


def _get_bot_self_id(event: AstrMessageEvent) -> str:
    """Extract the bot's own platform ID from an event when exposed by the adapter."""
    get_self_id = getattr(event, "get_self_id", None)
    if callable(get_self_id):
        return _safe_str(get_self_id())
    return ""


def _is_at_or_wake(event: AstrMessageEvent) -> bool:
    """Return True when the host already marked this event as explicitly woken."""
    raw = getattr(event, "is_at_or_wake_command", False)
    if callable(raw):
        return bool(raw())
    return bool(raw)


def _has_existing_send_oper(event: AstrMessageEvent) -> bool:
    """Return True when another handler already registered a send operation on the event."""
    return bool(getattr(event, "_has_send_oper", False))


def _is_event_stopped(event: AstrMessageEvent) -> bool:
    """Return True when the host event has been marked stopped."""
    stopped = getattr(event, "is_stopped", None)
    if callable(stopped):
        return bool(stopped())
    return bool(stopped)


def _extract_event_payload(event: AstrMessageEvent) -> tuple[Sequence[object], str]:
    """Extract the message component chain and optional plain-text fallback from an event."""
    raw_msgs = event.get_messages()
    if (
        isinstance(raw_msgs, Sequence)
        and not isinstance(raw_msgs, (str, bytes, bytearray))
        and raw_msgs
    ):
        return raw_msgs, ""

    raw_fallback = getattr(event, "message_str", None)
    if isinstance(raw_fallback, str) and raw_fallback:
        return (), raw_fallback

    get_msg_str = getattr(event, "get_message_str", None)
    if callable(get_msg_str):
        candidate = get_msg_str()
        if isinstance(candidate, str) and candidate:
            return (), candidate

    return (), ""


def _extract_result_payload(result: object) -> tuple[Sequence[object], str]:
    """Extract the component chain and optional plain-text fallback from a message result."""
    raw_chain = getattr(result, "chain", None)
    if (
        isinstance(raw_chain, Sequence)
        and not isinstance(raw_chain, (str, bytes, bytearray))
        and raw_chain
    ):
        return raw_chain, ""

    get_plain_text = getattr(result, "get_plain_text", None)
    if callable(get_plain_text):
        plain = get_plain_text()
        if isinstance(plain, str) and plain:
            return (), plain

    raw_text = getattr(result, "text", None)
    if isinstance(raw_text, str) and raw_text:
        return (), raw_text

    return (), ""


def _extract_followup_signals(
    components: Sequence[object],
    fallback: str,
    bot_self_id: str,
) -> _FollowupSignals:
    """Defensively extract Stage-1 follow-up signals from a host component chain."""
    if not components:
        return _FollowupSignals(
            plain_text=fallback,
            image_comps=(),
            mentions_other=False,
            mentions_all=False,
            reply_to_other=False,
        )

    plain_parts: list[str] = []
    image_comps: list[object] = []
    mentions_other = False
    mentions_all = False
    reply_to_other = False

    for comp in components:
        comp_name = type(comp).__name__
        if comp_name == "Plain":
            raw_text = getattr(comp, "text", None)
            if isinstance(raw_text, str):
                stripped = raw_text.strip()
                if stripped:
                    plain_parts.append(stripped)
        elif comp_name == "Image":
            image_comps.append(comp)
        elif comp_name == "AtAll":
            mentions_all = True
        elif comp_name == "At":
            qq = _safe_str(getattr(comp, "qq", None))
            if qq:
                if qq.lower() == "all":
                    mentions_all = True
                elif not bot_self_id or qq != bot_self_id:
                    mentions_other = True
        elif comp_name == "Reply":
            reply_target = _safe_str(getattr(comp, "sender_id", None))
            if not reply_target or reply_target == "0":
                reply_target = _safe_str(getattr(comp, "qq", None))
            if (
                reply_target
                and reply_target != "0"
                and (not bot_self_id or reply_target != bot_self_id)
            ):
                reply_to_other = True

    return _FollowupSignals(
        plain_text=" ".join(plain_parts),
        image_comps=tuple(image_comps),
        mentions_other=mentions_other,
        mentions_all=mentions_all,
        reply_to_other=reply_to_other,
    )


async def _await_if_needed(value: object) -> object:
    """Await ``value`` when awaitable, otherwise return it directly."""
    if inspect.isawaitable(value):
        return await value
    return value


async def _convert_image_paths(
    image_comps: Sequence[object],
    group_key: str,
) -> list[str]:
    """Convert host ``Image`` components to local file paths with per-image fallback."""
    image_urls: list[str] = []
    for img in image_comps:
        converter = getattr(img, "convert_to_file_path", None)
        if not callable(converter):
            continue
        try:
            path = await _await_if_needed(converter())
        except Exception:
            logger.warning(
                "[group_awareness] Failed to convert follow-up image (group_key=%s)",
                group_key,
            )
            continue
        if isinstance(path, str):
            cleaned = path.strip()
            if cleaned:
                image_urls.append(cleaned)
    return image_urls


class GroupAwarenessPlugin(Star):
    """Shared group awareness and strict User ID identity recognition plugin for AstrBot."""

    def __init__(
        self,
        context: Context,
        config: AstrBotConfig | Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(context)
        self.config: AstrBotConfig | Mapping[str, Any] = config if config is not None else {}
        self._config_cache: ConfigSnapshotCache = ConfigSnapshotCache()
        self._formatter: MessageFormatter = MessageFormatter()
        self._prompt_builder: PromptBuilder = PromptBuilder()

        initial_settings, _ = self._config_cache.get_or_parse(self.config)
        self._buffer: GroupRingBuffer = GroupRingBuffer(max_size=initial_settings.buffer_max_size)
        self._followup_tracker: FollowupTracker = FollowupTracker()
        self._followup_in_flight: set[tuple[str, str]] = set()
        self._runtime: _CompiledRuntime = _CompiledRuntime(
            settings=initial_settings,
            identity_resolver=IdentityResolver(initial_settings),
        )

    def _get_runtime(self) -> _CompiledRuntime:
        """Return cached compiled runtime; rebuild and resize buffer only on config changes."""
        settings, changed = self._config_cache.get_or_parse(self.config)
        if changed:
            runtime = _CompiledRuntime(
                settings=settings,
                identity_resolver=IdentityResolver(settings),
            )
            self._runtime = runtime
            if settings.buffer_max_size != self._buffer.max_size:
                self._buffer.resize(settings.buffer_max_size)
            return runtime
        return self._runtime

    @staticmethod
    def _apply_prompt_blocks(req: ProviderRequest, blocks: PromptBlocks) -> None:
        """Strip built-in group context parts when needed and append plugin ``TextPart`` blocks."""
        injection_texts = blocks.injection_texts
        strip_indices = blocks.strip_builtin_indices
        if not strip_indices and not injection_texts:
            return

        parts = getattr(req, "extra_user_content_parts", None)
        if not isinstance(parts, list):
            if isinstance(parts, Sequence) and not isinstance(parts, (str, bytes, bytearray)):
                parts = list(parts)
            else:
                parts = []
            req.extra_user_content_parts = parts

        if strip_indices:
            if len(strip_indices) == 1:
                idx = strip_indices[0]
                if 0 <= idx < len(parts):
                    del parts[idx]
            else:
                remove_set = frozenset(strip_indices)
                parts[:] = [part for idx, part in enumerate(parts) if idx not in remove_set]

        for text in injection_texts:
            parts.append(TextPart(text=text))

    async def _run_intent_gate(
        self,
        *,
        group_key: str,
        settings: PluginSettings,
        sender_tag: str,
        current_message_text: str,
        exclude_seq: int | None,
    ) -> bool:
        """Execute Stage-2 lightweight LLM intent gate and return True iff follow-up is allowed."""
        provider_id = settings.followup_intent_provider_id
        fallback_allow = settings.followup_intent_fallback_allow
        if not provider_id:
            logger.warning(
                "[group_awareness] Intent gate provider_id is empty "
                "(group_key=%s, fallback_allow=%s)",
                group_key,
                fallback_allow,
            )
            return fallback_allow

        get_provider = getattr(self.context, "get_provider_by_id", None)
        if not callable(get_provider):
            logger.warning(
                "[group_awareness] Intent gate context lacks get_provider_by_id "
                "(group_key=%s, fallback_allow=%s)",
                group_key,
                fallback_allow,
            )
            return fallback_allow

        try:
            provider = get_provider(provider_id)
        except Exception:
            logger.warning(
                "[group_awareness] Intent gate provider lookup failed "
                "(group_key=%s, fallback_allow=%s)",
                group_key,
                fallback_allow,
            )
            return fallback_allow

        text_chat = getattr(provider, "text_chat", None) if provider is not None else None
        if provider is None or not callable(text_chat):
            logger.warning(
                "[group_awareness] Intent gate provider unavailable "
                "(group_key=%s, fallback_allow=%s)",
                group_key,
                fallback_allow,
            )
            return fallback_allow

        recent = self._buffer.peek_recent(
            group_key,
            limit=settings.followup_intent_context_messages,
        )
        gate_prompt = build_intent_gate_prompt(
            recent,
            current_sender_tag=sender_tag,
            current_message_text=current_message_text,
            bot_display_name=settings.bot_display_name,
            exclude_seq=exclude_seq,
        )

        try:
            pending = text_chat(
                prompt=gate_prompt,
                session_id=uuid.uuid4().hex,
                persist=False,
                request_max_retries=1,
            )
            if not inspect.isawaitable(pending):
                logger.warning(
                    "[group_awareness] Intent gate text_chat is not awaitable "
                    "(group_key=%s, fallback_allow=%s)",
                    group_key,
                    fallback_allow,
                )
                return fallback_allow
            resp = await asyncio.wait_for(
                pending,
                timeout=settings.followup_intent_timeout_seconds,
            )
        except TimeoutError:
            logger.warning(
                "[group_awareness] Intent gate timed out "
                "(group_key=%s, timeout=%.2fs, fallback_allow=%s)",
                group_key,
                settings.followup_intent_timeout_seconds,
                fallback_allow,
            )
            return fallback_allow
        except Exception:
            logger.warning(
                "[group_awareness] Intent gate call failed (group_key=%s, fallback_allow=%s)",
                group_key,
                fallback_allow,
            )
            return fallback_allow

        raw_answer = getattr(resp, "completion_text", None)
        if raw_answer is not None and not isinstance(raw_answer, str):
            raw_answer = str(raw_answer)
        gate_decision = parse_intent_gate_answer(raw_answer)
        return gate_decision.allowed

    async def _get_active_conversation(self, umo: str) -> object | None:
        """Fetch the existing active conversation for ``umo`` without creating a new one."""
        if not umo:
            return None
        conv_mgr = getattr(self.context, "conversation_manager", None)
        if conv_mgr is None:
            return None
        get_curr_cid = getattr(conv_mgr, "get_curr_conversation_id", None)
        get_conv = getattr(conv_mgr, "get_conversation", None)
        if not callable(get_curr_cid) or not callable(get_conv):
            return None
        cid = await _await_if_needed(get_curr_cid(umo))
        if not cid:
            return None
        return await _await_if_needed(get_conv(umo, cid))

    @filter.event_message_type(EventMessageType.GROUP_MESSAGE)
    async def on_group_message(self, event: AstrMessageEvent) -> AsyncIterator[ProviderRequest]:
        """Hook 1: record group chatter, clear state on reset, and drive natural follow-up."""
        group_key = ""
        try:
            group_id = _safe_str(event.get_group_id())
            if not group_id or not _is_group_message_type(event):
                return

            runtime = self._get_runtime()
            settings = runtime.settings
            if not settings.enabled:
                return

            platform_id = _safe_str(event.get_platform_id())
            if not is_group_enabled(settings, platform_id, group_id):
                return

            group_key = make_group_key(platform_id, group_id)
            components, fallback = _extract_event_payload(event)

            # First-line safety net: detect /reset and /new before command-handler filtering.
            if self._formatter.detect_reset_command(components, raw_text_fallback=fallback):
                umo = _safe_str(getattr(event, "unified_msg_origin", ""))
                if umo:
                    self._buffer.reset_cursor(group_key, umo)
                sender_id = _safe_str(event.get_sender_id())
                if sender_id:
                    self._followup_tracker.clear_user(group_key, sender_id)
                return

            if event.get_extra(_EXTRA_HANDLERS_PARSED_PARAMS):
                return

            bot_self_id = _get_bot_self_id(event)
            resolver = runtime.identity_resolver
            normalized = self._formatter.format_components(
                components,
                settings=settings,
                identity_lookup=resolver,
                bot_self_id=bot_self_id,
                raw_text_fallback=fallback,
            )
            if not normalized.should_record:
                return

            sender_id = _safe_str(event.get_sender_id())
            sender_name = _safe_str(event.get_sender_name())
            sender_tag = resolver.lookup_display_tag(sender_id, sender_name)
            umo = _safe_str(getattr(event, "unified_msg_origin", ""))
            seq = self._buffer.append_user_message(
                group_key=group_key,
                sender_id=sender_id,
                sender_tag=sender_tag,
                content=normalized.text,
                umo=umo,
            )
            if seq > 0:
                event.set_extra(_EXTRA_RECORD_SEQ, seq)

            # Zero-overhead fast exit when follow-up is disabled (100% v0.1.0 parity).
            if not settings.followup_enable:
                return

            # Anti-double-reply guards before entering follow-up evaluation.
            if (
                not sender_id
                or normalized.is_command
                or _is_at_or_wake(event)
                or _has_existing_send_oper(event)
                or _is_event_stopped(event)
            ):
                return

            flight_key = (group_key, sender_id)
            if flight_key in self._followup_in_flight:
                return

            signals = _extract_followup_signals(components, fallback, bot_self_id)
            sender_identity = resolver.resolve(sender_id, sender_name)
            candidate = FollowupCandidateInput(
                group_key=group_key,
                sender_id=sender_id,
                sender_role=sender_identity.role,
                plain_text=signals.plain_text,
                normalized_text=normalized.text,
                has_image=bool(signals.image_comps),
                is_at_or_wake=False,
                is_command=normalized.is_command,
                mentions_other=signals.mentions_other,
                mentions_all=signals.mentions_all,
                reply_to_other=signals.reply_to_other,
                bot_self_id=bot_self_id,
            )
            decision = evaluate_followup_candidate(candidate, settings, self._followup_tracker)
            if not decision.allowed:
                return

            self._followup_in_flight.add(flight_key)
            try:
                if decision.needs_intent_gate:
                    gate_allowed = await self._run_intent_gate(
                        group_key=group_key,
                        settings=settings,
                        sender_tag=sender_identity.display_tag,
                        current_message_text=normalized.text or signals.plain_text,
                        exclude_seq=seq if seq > 0 else None,
                    )
                    if not gate_allowed:
                        return

                if _has_existing_send_oper(event) or _is_event_stopped(event):
                    return

                conv = await self._get_active_conversation(umo)
                if conv is None:
                    return

                image_urls = await _convert_image_paths(signals.image_comps, group_key)
                if not image_urls and is_meaningless_text(signals.plain_text):
                    return

                if _has_existing_send_oper(event) or _is_event_stopped(event):
                    return

                request_llm = getattr(event, "request_llm", None)
                if not callable(request_llm):
                    return

                prompt_text = signals.plain_text.strip() or normalized.text
                event.set_extra(_EXTRA_FOLLOWUP_TRIGGERED, True)
                yield request_llm(
                    prompt=prompt_text,
                    session_id=_safe_str(getattr(event, "session_id", "")),
                    image_urls=image_urls,
                    conversation=conv,
                )
            finally:
                self._followup_in_flight.discard(flight_key)
        except Exception:
            logger.exception(
                "[group_awareness] Error in on_group_message (group_key=%s)",
                group_key or "<none>",
            )

    @filter.on_llm_request(priority=-10)
    async def on_llm_request(self, event: AstrMessageEvent, req: ProviderRequest) -> None:
        """Hook 2: inject sender identity reminder and incremental shared group context."""
        group_key = ""
        try:
            runtime = self._get_runtime()
            settings = runtime.settings
            if not settings.enabled:
                return

            group_id = _safe_str(event.get_group_id())
            is_group = bool(group_id) and _is_group_message_type(event)

            if not is_group:
                # Private / non-group chat: strictly forbidden to access buffer or tracker.
                if not (settings.inject_identity_reminder and settings.inject_identity_in_private):
                    return
                private_identity = runtime.identity_resolver.resolve(
                    _safe_str(event.get_sender_id()),
                    _safe_str(event.get_sender_name()),
                )
                blocks = self._prompt_builder.build(
                    identity=private_identity,
                    records=(),
                    settings=settings,
                    is_group=False,
                )
                self._apply_prompt_blocks(req, blocks)
                return

            platform_id = _safe_str(event.get_platform_id())
            if not is_group_enabled(settings, platform_id, group_id):
                return

            event.set_extra(_EXTRA_LLM_TRIGGERED, True)
            group_key = make_group_key(platform_id, group_id)

            group_identity: SenderIdentity | None = None
            if settings.inject_identity_reminder:
                group_identity = runtime.identity_resolver.resolve(
                    _safe_str(event.get_sender_id()),
                    _safe_str(event.get_sender_name()),
                )

            umo = _safe_str(getattr(event, "unified_msg_origin", ""))
            raw_seq = event.get_extra(_EXTRA_RECORD_SEQ)
            exclude_seq = (
                raw_seq if isinstance(raw_seq, int) and not isinstance(raw_seq, bool) else None
            )
            is_fresh_session = not bool(getattr(req, "contexts", None))
            delta = self._buffer.fetch_delta(
                group_key=group_key,
                umo=umo,
                exclude_seq=exclude_seq,
                is_fresh_session=is_fresh_session,
                max_inject=settings.max_inject_messages,
                initial_inject=settings.initial_inject_messages,
            )

            raw_parts = getattr(req, "extra_user_content_parts", None)
            existing_parts: Sequence[object] = (
                raw_parts
                if isinstance(raw_parts, Sequence)
                and not isinstance(raw_parts, (str, bytes, bytearray))
                else ()
            )
            blocks = self._prompt_builder.build(
                identity=group_identity,
                records=delta,
                settings=settings,
                is_group=True,
                existing_parts=existing_parts,
            )
            self._apply_prompt_blocks(req, blocks)
        except Exception:
            logger.exception(
                "[group_awareness] Error in on_llm_request (group_key=%s)",
                group_key or "<none>",
            )

    @filter.after_message_sent()
    async def on_after_message_sent(self, event: AstrMessageEvent) -> None:
        """Hook 3: refresh follow-up window and record LLM-generated bot group replies."""
        group_key = ""
        try:
            # First-line O(1) short-circuit: skip command receipts, private replies, non-LLM sends.
            if event.get_extra(_EXTRA_LLM_TRIGGERED) is not True:
                return

            group_id = _safe_str(event.get_group_id())
            if not group_id or not _is_group_message_type(event):
                return

            runtime = self._get_runtime()
            settings = runtime.settings
            if not settings.enabled or (
                not settings.followup_enable and not settings.record_bot_replies
            ):
                return

            platform_id = _safe_str(event.get_platform_id())
            if not is_group_enabled(settings, platform_id, group_id):
                return

            result = event.get_result()
            if result is None:
                return

            sender_id = ""
            # Refresh sticky follow-up window independently of record_bot_replies.
            if settings.followup_enable:
                sender_id = _safe_str(event.get_sender_id())
                if sender_id:
                    group_key = make_group_key(platform_id, group_id)
                    self._followup_tracker.mark_bot_replied(
                        group_key,
                        sender_id,
                        is_followup=event.get_extra(_EXTRA_FOLLOWUP_TRIGGERED) is True,
                    )

            if not settings.record_bot_replies:
                return

            components, fallback = _extract_result_payload(result)
            if not components and not fallback:
                return

            resolver = runtime.identity_resolver
            normalized = self._formatter.format_components(
                components,
                settings=settings,
                identity_lookup=resolver,
                bot_self_id=_get_bot_self_id(event),
                raw_text_fallback=fallback,
            )
            # LLM replies starting with '/' are legitimate replies, not user slash commands.
            reply_text = normalized.text
            if not reply_text:
                return

            if not sender_id:
                sender_id = _safe_str(event.get_sender_id())
            sender_name = _safe_str(event.get_sender_name())
            reply_to_tag = (
                resolver.lookup_display_tag(sender_id, sender_name)
                if (sender_id or sender_name)
                else ""
            )
            if not group_key:
                group_key = make_group_key(platform_id, group_id)
            umo = _safe_str(getattr(event, "unified_msg_origin", ""))
            self._buffer.append_bot_reply(
                group_key=group_key,
                umo=umo,
                bot_name=settings.bot_display_name,
                reply_to_tag=reply_to_tag,
                content=reply_text,
            )
        except Exception:
            logger.exception(
                "[group_awareness] Error in on_after_message_sent (group_key=%s)",
                group_key or "<none>",
            )


__all__ = ("GroupAwarenessPlugin",)
