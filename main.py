"""AstrBot v4.30.5 host adapter and composition root for astrbot_plugin_group_awareness (Layer 4).

This module is the sole entry point permitted to import ``astrbot.*`` interfaces.
All domain logic (config parsing, identity resolution, shared ring buffer, message
normalization, and prompt assembly) is delegated to ``core/``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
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
    from .core.formatter import MessageFormatter
    from .core.identity import IdentityResolver
    from .core.models import PluginSettings, PromptBlocks, SenderIdentity, make_group_key
    from .core.prompt_builder import PromptBuilder
else:
    from core.buffer import GroupRingBuffer
    from core.config import ConfigSnapshotCache, is_group_enabled
    from core.formatter import MessageFormatter
    from core.identity import IdentityResolver
    from core.models import PluginSettings, PromptBlocks, SenderIdentity, make_group_key
    from core.prompt_builder import PromptBuilder

_EXTRA_RECORD_SEQ: Final[str] = "_ga_record_seq"
_EXTRA_LLM_TRIGGERED: Final[str] = "_ga_llm_triggered"
_EXTRA_HANDLERS_PARSED_PARAMS: Final[str] = "handlers_parsed_params"


@dataclass(frozen=True, slots=True)
class _CompiledRuntime:
    """Immutable compiled runtime snapshot pairing settings with its identity resolver."""

    settings: PluginSettings
    identity_resolver: IdentityResolver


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

    @filter.event_message_type(EventMessageType.GROUP_MESSAGE)
    async def on_group_message(self, event: AstrMessageEvent) -> None:
        """Hook 1: record public group chatter and reset cursors on ``/reset`` or ``/new``."""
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
                return

            if event.get_extra(_EXTRA_HANDLERS_PARSED_PARAMS):
                return

            resolver = runtime.identity_resolver
            normalized = self._formatter.format_components(
                components,
                settings=settings,
                identity_lookup=resolver,
                bot_self_id=_get_bot_self_id(event),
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
                # Private / non-group chat: strictly forbidden to access GroupRingBuffer.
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
        """Hook 3: record LLM-generated bot group replies and advance only the target UMO cursor."""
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
            if not settings.enabled or not settings.record_bot_replies:
                return

            platform_id = _safe_str(event.get_platform_id())
            if not is_group_enabled(settings, platform_id, group_id):
                return

            result = event.get_result()
            if result is None:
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

            sender_id = _safe_str(event.get_sender_id())
            sender_name = _safe_str(event.get_sender_name())
            reply_to_tag = (
                resolver.lookup_display_tag(sender_id, sender_name)
                if (sender_id or sender_name)
                else ""
            )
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
