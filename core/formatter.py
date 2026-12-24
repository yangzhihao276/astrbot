"""Host-agnostic message component normalizer, command detector, and bounded truncator (Layer 3).

Depends strictly on Python 3.11+ standard library, ``core.models``, and ``core.ports``.
Uses duck typing (``type(comp).__name__`` and ``getattr``) so host message component
classes from ``astrbot`` are never imported inside ``core/``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Final, cast

from .models import NormalizedMessage, PluginSettings
from .ports import IdentityLookupPort

_STATIC_MEDIA_TOKENS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "AtAll": "[@全体成员]",
        "Image": "[图片]",
        "Face": "[表情]",
        "Record": "[语音]",
        "Video": "[视频]",
        "File": "[文件]",
    }
)
_MEDIA_COMPONENT_NAMES: Final[frozenset[str]] = frozenset((*_STATIC_MEDIA_TOKENS, "At", "Reply"))
_RESET_COMMANDS: Final[frozenset[str]] = frozenset({"/reset", "/new"})

_REPLY_MAX_CHARS: Final[int] = 40
_ELLIPSIS: Final[str] = "…"
_RESET_TOKEN_PROBE_LEN: Final[int] = 16
_LEADING_WS_FAST_LEN: Final[int] = 512
_AT_NAME_FAST_LEN: Final[int] = 512


_ADAPTIVE_WINDOW_MIN: Final[int] = 192
_ADAPTIVE_WINDOW_MAX: Final[int] = 4096


def _collapse_whitespace_bounded(text: str, max_chars: int) -> tuple[str, bool]:
    """Collapse Unicode whitespace to single spaces with O(max_chars) early stop.

    Returns ``(prefix, exceeded)`` which is strictly equivalent to::

        collapsed = " ".join(text.split())
        (collapsed[:max_chars], True) if len(collapsed) > max_chars else (collapsed, False)
    """
    if not text:
        return "", False
    if max_chars <= 0:
        if text.isspace():
            return "", False
        return "", True

    fast_threshold = max_chars * 4
    if fast_threshold < 512:
        fast_threshold = 512
    text_len = len(text)
    if text_len <= fast_threshold:
        collapsed = " ".join(text.split())
        if len(collapsed) > max_chars:
            return collapsed[:max_chars], True
        return collapsed, False

    window = max_chars * 2
    if window < _ADAPTIVE_WINDOW_MIN:
        window = _ADAPTIVE_WINDOW_MIN

    first_chunk = text[:window]
    first_words = first_chunk.split()
    if first_words:
        first_segment = " ".join(first_words)
        first_len = len(first_segment)
        if first_len > max_chars:
            return first_segment[:max_chars], True
        out_parts: list[str] = [first_segment]
        out_len = first_len
        pending_space = first_chunk[-1].isspace()
        last_yield = first_len
    else:
        out_parts = []
        out_len = 0
        pending_space = False
        last_yield = 0

    pos = window
    last_step = window
    while pos < text_len:
        if out_len >= max_chars:
            if not text[pos].isspace():
                return "".join(out_parts), True
            while pos < text_len:
                if not text[pos : pos + _ADAPTIVE_WINDOW_MAX].isspace():
                    return "".join(out_parts), True
                pos += _ADAPTIVE_WINDOW_MAX
            return "".join(out_parts), False

        remaining = max_chars - out_len
        if last_yield * 4 < last_step:
            window *= 2
            if window > _ADAPTIVE_WINDOW_MAX:
                window = _ADAPTIVE_WINDOW_MAX
            step = window
        else:
            step = remaining * 3
            if step < _ADAPTIVE_WINDOW_MIN:
                step = _ADAPTIVE_WINDOW_MIN
            elif step > window:
                step = window

        end = pos + step
        chunk = text[pos:end]
        pos = end
        last_step = step

        words = chunk.split()
        if not words:
            if out_len > 0:
                pending_space = True
            last_yield = 0
            continue

        if out_len > 0 and (pending_space or chunk[0].isspace()):
            out_parts.append(" ")
            out_len += 1
            remaining -= 1

        segment = " ".join(words)
        seg_len = len(segment)
        if seg_len > remaining:
            if remaining > 0:
                out_parts.append(segment[:remaining])
            return "".join(out_parts), True

        out_parts.append(segment)
        out_len += seg_len
        pending_space = chunk[-1].isspace()
        last_yield = seg_len

    return "".join(out_parts), False


def _classify_plain_text(text: str) -> tuple[bool, bool] | None:
    """Classify the first non-whitespace ``Plain`` text for slash/reset commands.

    Returns ``None`` if ``text`` is empty or whitespace-only; otherwise returns
    ``(is_command, is_reset_command)`` with O(1) fast rejection for non-command text.
    """
    if not text:
        return None

    first_char = text[0]
    if not first_char.isspace():
        if first_char != "/":
            return False, False
        token = text[:_RESET_TOKEN_PROBE_LEN].split(maxsplit=1)[0].lower()
        return True, token in _RESET_COMMANDS

    text_len = len(text)
    if text_len <= _LEADING_WS_FAST_LEN:
        stripped = text.lstrip()
        if not stripped:
            return None
        if not stripped.startswith("/"):
            return False, False
        token = stripped[:_RESET_TOKEN_PROBE_LEN].split(maxsplit=1)[0].lower()
        return True, token in _RESET_COMMANDS

    pos = 0
    while pos < text_len:
        chunk = text[pos : pos + _LEADING_WS_FAST_LEN]
        stripped = chunk.lstrip()
        if stripped:
            if not stripped.startswith("/"):
                return False, False
            start_idx = pos + (len(chunk) - len(stripped))
            probe = text[start_idx : start_idx + _RESET_TOKEN_PROBE_LEN]
            token = probe.split(maxsplit=1)[0].lower()
            return True, token in _RESET_COMMANDS
        pos += _LEADING_WS_FAST_LEN
    return None


def _extract_reply_quote_from_chain(chain: Sequence[object]) -> tuple[str, bool]:
    """Extract and whitespace-collapse ``Plain`` text from a ``Reply.chain`` within 40 chars."""
    quote_parts: list[str] = []
    quote_len = 0
    quote_exceeded = False

    for sub in chain:
        if type(sub).__name__ != "Plain":
            continue
        sub_text = getattr(sub, "text", None)
        if not isinstance(sub_text, str) or not sub_text:
            continue
        sep = 1 if quote_parts else 0
        remaining = _REPLY_MAX_CHARS - quote_len - sep
        collapsed, exceeded = _collapse_whitespace_bounded(sub_text, remaining)
        if exceeded:
            quote_exceeded = True
            if (sep and quote_len < _REPLY_MAX_CHARS) or collapsed:
                quote_parts.append(collapsed)
            break
        if collapsed:
            quote_parts.append(collapsed)
            quote_len += sep + len(collapsed)

    if not quote_parts:
        return "", False
    return " ".join(quote_parts), quote_exceeded


def _format_reply(comp: object) -> str:
    """Format a ``Reply`` component as ``[引用: <summary>]`` (40-char cap) or ``[引用]``."""
    msg_str = getattr(comp, "message_str", None)
    if isinstance(msg_str, str) and msg_str:
        quote, exceeded = _collapse_whitespace_bounded(msg_str, _REPLY_MAX_CHARS)
        if quote:
            return f"[引用: {quote}{_ELLIPSIS}]" if exceeded else f"[引用: {quote}]"

    chain: object = getattr(comp, "chain", None)
    if isinstance(chain, Sequence) and not isinstance(chain, (str, bytes, bytearray)):
        quote, exceeded = _extract_reply_quote_from_chain(cast("Sequence[object]", chain))
        if quote:
            return f"[引用: {quote}{_ELLIPSIS}]" if exceeded else f"[引用: {quote}]"

    fallback_text = getattr(comp, "text", None)
    if isinstance(fallback_text, str) and fallback_text:
        quote, exceeded = _collapse_whitespace_bounded(fallback_text, _REPLY_MAX_CHARS)
        if quote:
            return f"[引用: {quote}{_ELLIPSIS}]" if exceeded else f"[引用: {quote}]"

    return "[引用]"


def _clean_short_label(raw: object, limit: int) -> str:
    """Collapse whitespace on an ``At`` name/label while bounding adversarial lengths."""
    if not raw or isinstance(raw, bool):
        return ""
    raw_str = raw if isinstance(raw, str) else str(raw)
    if len(raw_str) <= max(limit, _AT_NAME_FAST_LEN):
        return " ".join(raw_str.split())
    collapsed, _ = _collapse_whitespace_bounded(raw_str, limit)
    return collapsed


class MessageFormatter:
    """Host-agnostic message component chain normalizer, command detector, and truncator."""

    __slots__ = ()

    def detect_reset_command(
        self,
        components: Sequence[object],
        raw_text_fallback: str = "",
    ) -> bool:
        """Return True iff the message is a ``/reset`` or ``/new`` command (case-insensitive)."""
        if not components:
            if not raw_text_fallback:
                return False
            result = _classify_plain_text(raw_text_fallback)
            return result[1] if result is not None else False

        for comp in components:
            if type(comp).__name__ != "Plain":
                continue
            raw_text = getattr(comp, "text", None)
            if not isinstance(raw_text, str) or not raw_text:
                continue
            result = _classify_plain_text(raw_text)
            if result is not None:
                return result[1]
        return False

    def format_components(
        self,
        components: Sequence[object],
        *,
        settings: PluginSettings,
        identity_lookup: IdentityLookupPort | None = None,
        bot_self_id: str = "",
        raw_text_fallback: str = "",
    ) -> NormalizedMessage:
        """Normalize, filter, and budget-truncate a message component chain."""
        limit = settings.max_chars_per_message
        if limit < 1:
            limit = 1

        comp_len = len(components)
        if comp_len == 0:
            if not raw_text_fallback:
                return NormalizedMessage("", False, False, False, False)
            first_char = raw_text_fallback[0]
            if first_char != "/" and not first_char.isspace():
                is_command = False
                is_reset_command = False
            else:
                cmd_result = _classify_plain_text(raw_text_fallback)
                if cmd_result is None:
                    return NormalizedMessage("", False, False, False, False)
                is_command, is_reset_command = cmd_result
            text, truncated = _collapse_whitespace_bounded(raw_text_fallback, limit)
            if truncated:
                text = f"{text}{_ELLIPSIS}"
            return NormalizedMessage(text, is_command, is_reset_command, truncated, False)

        if comp_len == 1:
            comp0 = components[0]
            if type(comp0).__name__ == "Plain":
                raw_text = getattr(comp0, "text", None)
                if not isinstance(raw_text, str) or not raw_text:
                    return NormalizedMessage("", False, False, False, False)
                first_char = raw_text[0]
                if first_char != "/" and not first_char.isspace():
                    is_command = False
                    is_reset_command = False
                else:
                    cmd_result = _classify_plain_text(raw_text)
                    if cmd_result is None:
                        return NormalizedMessage("", False, False, False, False)
                    is_command, is_reset_command = cmd_result
                text, truncated = _collapse_whitespace_bounded(raw_text, limit)
                if truncated:
                    text = f"{text}{_ELLIPSIS}"
                return NormalizedMessage(text, is_command, is_reset_command, truncated, False)

        parts: list[str] = []
        total_len = 0
        truncated = False
        has_media = False
        seen_leading_plain = False
        is_command = False
        is_reset_command = False
        normalized_bot_id = bot_self_id.strip() if bot_self_id else ""
        bot_display_name: str | None = None
        plain_type: type[object] | None = None

        comp_iter = iter(components)
        for comp in comp_iter:
            comp_type = type(comp)
            comp_name = comp_type.__name__

            if comp_name == "Plain":
                plain_type = comp_type
                raw_text = getattr(comp, "text", None)
                if not isinstance(raw_text, str) or not raw_text:
                    continue
                if not seen_leading_plain:
                    cmd_result = _classify_plain_text(raw_text)
                    if cmd_result is None:
                        continue
                    is_command, is_reset_command = cmd_result
                    seen_leading_plain = True

                sep = 1 if parts else 0
                remaining = limit - total_len - sep
                collapsed, exceeded = _collapse_whitespace_bounded(raw_text, remaining)
                if exceeded:
                    truncated = True
                    if (sep and total_len < limit) or collapsed:
                        parts.append(collapsed)
                    break
                if collapsed:
                    parts.append(collapsed)
                    total_len += sep + len(collapsed)
                continue

            static_token = _STATIC_MEDIA_TOKENS.get(comp_name)
            if static_token is not None:
                has_media = True
                token = static_token
            elif comp_name == "At":
                raw_qq = getattr(comp, "qq", None)
                target_id = str(raw_qq).strip() if raw_qq and not isinstance(raw_qq, bool) else ""
                fallback_name = _clean_short_label(getattr(comp, "name", None), limit)
                if not target_id and not fallback_name:
                    continue
                has_media = True
                sep = 1 if parts else 0
                if limit - total_len - sep <= 0:
                    truncated = True
                    if sep and total_len < limit:
                        parts.append("")
                    break
                if normalized_bot_id and target_id == normalized_bot_id:
                    if bot_display_name is None:
                        bot_display_name = " ".join(settings.bot_display_name.split()) or "助手"
                    token = f"@{bot_display_name}"
                elif target_id and identity_lookup is not None:
                    raw_tag = identity_lookup.lookup_display_tag(target_id, fallback_name)
                    tag = " ".join(raw_tag.split()) if raw_tag else ""
                    label = tag or fallback_name or " ".join(target_id.split())[:8]
                    token = f"@{label}"
                else:
                    label = fallback_name or " ".join(target_id.split())[:8]
                    token = f"@{label}"
            elif comp_name == "Reply":
                has_media = True
                sep = 1 if parts else 0
                if limit - total_len - sep <= 0:
                    truncated = True
                    if sep and total_len < limit:
                        parts.append("")
                    break
                token = _format_reply(comp)
            else:
                continue

            sep = 1 if parts else 0
            remaining = limit - total_len - sep
            if len(token) > remaining:
                truncated = True
                if remaining > 0:
                    parts.append(token[:remaining])
                elif sep and total_len < limit:
                    parts.append("")
                break
            parts.append(token)
            total_len += sep + len(token)

        if truncated:
            if not has_media and seen_leading_plain:
                media_names = _MEDIA_COMPONENT_NAMES
                _type = type
                for rest_comp in comp_iter:
                    rest_type = _type(rest_comp)
                    if rest_type is plain_type:
                        continue
                    if rest_type.__name__ in media_names:
                        has_media = True
                        break
            elif not has_media or not seen_leading_plain:
                media_names = _MEDIA_COMPONENT_NAMES
                for rest_comp in comp_iter:
                    rest_name = type(rest_comp).__name__
                    if not has_media and rest_name in media_names:
                        has_media = True
                        if seen_leading_plain:
                            break
                    if not seen_leading_plain and rest_name == "Plain":
                        rest_raw = getattr(rest_comp, "text", None)
                        if isinstance(rest_raw, str) and rest_raw:
                            cmd_result = _classify_plain_text(rest_raw)
                            if cmd_result is not None:
                                is_command, is_reset_command = cmd_result
                                seen_leading_plain = True
                                if has_media:
                                    break

        if not parts:
            return NormalizedMessage(
                text="",
                is_command=is_command,
                is_reset_command=is_reset_command,
                truncated=False,
                has_media=has_media,
            )

        rendered = parts[0] if len(parts) == 1 else " ".join(parts)
        if truncated:
            rendered = f"{rendered}{_ELLIPSIS}"

        return NormalizedMessage(
            text=rendered,
            is_command=is_command,
            is_reset_command=is_reset_command,
            truncated=truncated,
            has_media=has_media,
        )


__all__ = ("MessageFormatter",)
