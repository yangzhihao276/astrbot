"""Follow-up sticky window tracker, Stage-1 hard rules, and Stage-2 intent gate (Layer 2).

Pure Python 3.11+ standard-library domain module depending solely on
``core.models`` and ``core.ports`` (zero ``astrbot`` imports, zero network/disk
I/O, zero background tasks or locks).
"""

from __future__ import annotations

import math
import re
import time
import unicodedata
from collections import OrderedDict
from collections.abc import Callable, Sequence
from typing import Final

from .models import (
    FollowupCandidateInput,
    FollowupDecision,
    FollowupState,
    GroupRecord,
    IntentGateDecision,
    PluginSettings,
)
from .ports import FollowupTrackerPort

DEFAULT_MAX_TRACKED_GROUPS: Final[int] = 1024
DEFAULT_MAX_TRACKED_USERS_PER_GROUP: Final[int] = 512
DEFAULT_STALE_TTL_SECONDS: Final[float] = 600.0

_NO_EARLIER_RECORDS_TEXT: Final[str] = "（无更早群聊记录）"
_EMPTY_MESSAGE_PLACEHOLDER: Final[str] = "（无文本内容）"
_MAX_INTENT_MESSAGE_CHARS: Final[int] = 400

_THINK_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"<think>.*?</think>",
    re.IGNORECASE | re.DOTALL,
)
_INTENT_WRAPPER_CHARS: Final[str] = " \t\r\n\"'`*“”‘’"
_INTENT_TRAILING_PUNCT_CHARS: Final[str] = ".!?。！？,，、;；:"


class FollowupTracker:
    """Bounded two-level LRU sticky-window tracker implementing ``FollowupTrackerPort``.

    Purely synchronous and lock-free (safe within AstrBot's single-threaded
    ``asyncio`` event loop), backed by monotonic time and lazy read/write TTL
    expiration with zero background coroutines or timers.
    """

    __slots__ = (
        "_clock",
        "_groups",
        "_max_groups",
        "_max_users_per_group",
        "_stale_ttl_seconds",
    )

    def __init__(
        self,
        *,
        max_groups: int = DEFAULT_MAX_TRACKED_GROUPS,
        max_users_per_group: int = DEFAULT_MAX_TRACKED_USERS_PER_GROUP,
        stale_ttl_seconds: float = DEFAULT_STALE_TTL_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._max_groups: int = max(1, max_groups)
        self._max_users_per_group: int = max(1, max_users_per_group)
        ttl = float(stale_ttl_seconds)
        if not math.isfinite(ttl):
            ttl = DEFAULT_STALE_TTL_SECONDS
        self._stale_ttl_seconds: float = max(1.0, ttl)
        self._clock: Callable[[], float] = time.monotonic if clock is None else clock
        self._groups: OrderedDict[str, OrderedDict[str, FollowupState]] = OrderedDict()

    @property
    def max_groups(self) -> int:
        """Maximum number of tracked groups retained in LRU order."""
        return self._max_groups

    @property
    def max_users_per_group(self) -> int:
        """Maximum number of tracked users retained per group in LRU order."""
        return self._max_users_per_group

    @property
    def stale_ttl_seconds(self) -> float:
        """TTL in seconds after which idle sticky-window entries are lazily evicted."""
        return self._stale_ttl_seconds

    def group_count(self) -> int:
        """Return the current number of tracked non-empty group buckets."""
        return len(self._groups)

    def total_entries(self) -> int:
        """Return the total number of tracked user entries across all groups."""
        return sum(len(bucket) for bucket in self._groups.values())

    def now(self) -> float:
        """Return current monotonic clock reading in seconds."""
        return self._clock()

    def _is_stale(self, state: FollowupState, now: float) -> bool:
        """Return True if ``state`` exceeded stale TTL or sits ahead of current clock."""
        elapsed = now - state.last_bot_reply_ts
        return elapsed < 0.0 or elapsed > self._stale_ttl_seconds

    def _evict_stale_head(
        self,
        bucket: OrderedDict[str, FollowupState],
        now: float,
    ) -> None:
        """Amortized O(1) lazy cleanup of stale entries at the head of a group bucket."""
        while bucket:
            oldest_uid, oldest_state = next(iter(bucket.items()))
            if self._is_stale(oldest_state, now):
                del bucket[oldest_uid]
            else:
                break

    def get_state(self, group_key: str, sender_id: str) -> FollowupState | None:
        """Return active sticky window state or ``None`` if absent/stale.

        Missing or empty keys never allocate buckets and never mutate LRU order.
        Stale or clock-rolled-back entries are lazily removed along with any
        newly emptied group bucket.
        """
        gkey = group_key.strip()
        uid = sender_id.strip()
        if not gkey or not uid:
            return None

        bucket = self._groups.get(gkey)
        if bucket is None:
            return None

        state = bucket.get(uid)
        if state is None:
            return None

        now = self.now()
        if self._is_stale(state, now):
            del bucket[uid]
            if not bucket:
                del self._groups[gkey]
            return None

        bucket.move_to_end(uid)
        self._groups.move_to_end(gkey)
        return state

    def mark_bot_replied(
        self,
        group_key: str,
        sender_id: str,
        *,
        is_followup: bool,
    ) -> FollowupState:
        """Record a bot reply and refresh timestamp, turn counter, and two-level LRU."""
        now = self.now()
        gkey = group_key.strip()
        uid = sender_id.strip()
        if not gkey or not uid:
            return FollowupState(
                last_bot_reply_ts=now,
                consecutive_turns=1 if is_followup else 0,
            )

        bucket = self._groups.get(gkey)
        if bucket is None:
            bucket = OrderedDict[str, FollowupState]()
            self._groups[gkey] = bucket
        else:
            self._evict_stale_head(bucket, now)

        if is_followup:
            prev = bucket.get(uid)
            if prev is not None and not self._is_stale(prev, now):
                consecutive_turns = prev.consecutive_turns + 1
            else:
                consecutive_turns = 1
        else:
            consecutive_turns = 0

        state = FollowupState(
            last_bot_reply_ts=now,
            consecutive_turns=consecutive_turns,
        )
        bucket[uid] = state
        bucket.move_to_end(uid)
        while len(bucket) > self._max_users_per_group:
            bucket.popitem(last=False)

        self._groups.move_to_end(gkey)
        while len(self._groups) > self._max_groups:
            self._groups.popitem(last=False)

        return state

    def clear_user(self, group_key: str, sender_id: str) -> None:
        """Remove a single user's sticky window state and recycle the group bucket if empty."""
        gkey = group_key.strip()
        uid = sender_id.strip()
        if not gkey or not uid:
            return

        bucket = self._groups.get(gkey)
        if bucket is None:
            return

        bucket.pop(uid, None)
        if not bucket:
            del self._groups[gkey]

    def clear_group(self, group_key: str) -> None:
        """Remove all sticky window states associated with ``group_key``."""
        gkey = group_key.strip()
        if not gkey:
            return
        self._groups.pop(gkey, None)


def is_meaningless_text(text: str) -> bool:
    """Return True if ``text`` is blank or contains only punctuation/symbols/control chars.

    Any character in Unicode Letter (``L*``, including Latin/CJK/Kana/Hangul)
    or Number (``N*``) general categories marks the text as meaningful (returns
    ``False``).
    """
    if not text:
        return True
    return all(unicodedata.category(ch)[0] not in ("L", "N") for ch in text)


def evaluate_followup_candidate(
    candidate: FollowupCandidateInput,
    settings: PluginSettings,
    tracker: FollowupTrackerPort,
) -> FollowupDecision:
    """Evaluate Stage-1 hard rules in the frozen short-circuit order (docs/03 §2.6.2)."""
    if not settings.enabled or not settings.followup_enable:
        return FollowupDecision(allowed=False, reason="disabled")

    if candidate.is_at_or_wake:
        return FollowupDecision(allowed=False, reason="already_woken")

    if candidate.is_command:
        return FollowupDecision(allowed=False, reason="command")

    if settings.followup_scope == "partner_only" and candidate.sender_role != "partner":
        return FollowupDecision(allowed=False, reason="scope_excluded")

    state = tracker.get_state(candidate.group_key, candidate.sender_id)
    if state is None:
        return FollowupDecision(allowed=False, reason="no_active_window")

    elapsed = tracker.now() - state.last_bot_reply_ts
    if elapsed < 0.0 or elapsed > settings.followup_window_seconds:
        return FollowupDecision(
            allowed=False,
            reason="window_expired",
            remaining_seconds=0.0,
            consecutive_turns=state.consecutive_turns,
        )

    remaining = max(0.0, float(settings.followup_window_seconds) - elapsed)

    if state.consecutive_turns >= settings.followup_max_turns:
        return FollowupDecision(
            allowed=False,
            reason="max_turns_reached",
            remaining_seconds=remaining,
            consecutive_turns=state.consecutive_turns,
        )

    if candidate.mentions_all:
        return FollowupDecision(
            allowed=False,
            reason="mentions_all",
            remaining_seconds=remaining,
            consecutive_turns=state.consecutive_turns,
        )

    if candidate.mentions_other:
        return FollowupDecision(
            allowed=False,
            reason="mentions_other",
            remaining_seconds=remaining,
            consecutive_turns=state.consecutive_turns,
        )

    if candidate.reply_to_other:
        return FollowupDecision(
            allowed=False,
            reason="reply_to_other",
            remaining_seconds=remaining,
            consecutive_turns=state.consecutive_turns,
        )

    plain_stripped = candidate.plain_text.strip()
    if settings.followup_exclude_prefixes_lower and plain_stripped:
        lowered_leading = candidate.plain_text.lstrip().lower()
        for prefix in settings.followup_exclude_prefixes_lower:
            if prefix and lowered_leading.startswith(prefix):
                return FollowupDecision(
                    allowed=False,
                    reason="excluded_prefix",
                    remaining_seconds=remaining,
                    consecutive_turns=state.consecutive_turns,
                )

    if not candidate.has_image and is_meaningless_text(plain_stripped):
        return FollowupDecision(
            allowed=False,
            reason="empty_or_punctuation",
            remaining_seconds=remaining,
            consecutive_turns=state.consecutive_turns,
        )

    return FollowupDecision(
        allowed=True,
        reason="passed",
        needs_intent_gate=settings.followup_intent_gate_enable,
        remaining_seconds=remaining,
        consecutive_turns=state.consecutive_turns,
    )


def build_intent_gate_prompt(
    recent_records: Sequence[GroupRecord],
    *,
    current_sender_tag: str,
    current_message_text: str,
    bot_display_name: str,
    exclude_seq: int | None = None,
) -> str:
    """Build the compact (~200-token) binary YES/NO intent-gate prompt (docs/04 §7).

    Directly reuses ``GroupRecord.rendered_line`` and excludes ``exclude_seq``
    so the current incoming message never appears twice.
    """
    bot_name = bot_display_name.strip() or "助手"
    sender = current_sender_tag.strip() or "未知用户"

    normalized_msg = " ".join(current_message_text.split())
    if len(normalized_msg) > _MAX_INTENT_MESSAGE_CHARS:
        normalized_msg = normalized_msg[:_MAX_INTENT_MESSAGE_CHARS] + "…"
    if not normalized_msg:
        normalized_msg = _EMPTY_MESSAGE_PLACEHOLDER

    history_lines = [
        record.rendered_line
        for record in recent_records
        if exclude_seq is None or record.seq != exclude_seq
    ]
    history_block = "\n".join(history_lines) if history_lines else _NO_EARLIER_RECORDS_TEXT

    return (
        f"你是群聊对话意图分类器。请判断下方「当前新消息」是否是对机器人「{bot_name}」"
        "的继续对话或追问（包括补充说明、追问细节、直接回应机器人刚才的话），"
        "而不是在对群内其他人说话、群友间闲聊或无明确指向的感叹。\n\n"
        "[近期群聊记录]\n"
        f"{history_block}\n\n"
        "[当前新消息]\n"
        f"发言者：{sender}\n"
        f"内容：{normalized_msg}\n\n"
        "判定规则：\n"
        f"- 若「当前新消息」明显是在继续和「{bot_name}」对话或追问，输出 YES\n"
        "- 若是在与群内其他人聊天、转移给他人、或无法确定是在对机器人说话，输出 NO\n"
        "- 严格约束：只能输出单个英文单词 YES 或 NO，严禁输出任何解释、标点、代码块或多余内容。"
    )


def _normalize_intent_answer(raw_answer: str) -> str:
    """Strip optional closed ``<think>`` blocks, wrappers, and trailing punctuation."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_answer)
    prev: str | None = None
    while cleaned != prev:
        prev = cleaned
        cleaned = cleaned.strip(_INTENT_WRAPPER_CHARS).rstrip(_INTENT_TRAILING_PUNCT_CHARS)
    return cleaned.upper()


def parse_intent_gate_answer(raw_text: str | None) -> IntentGateDecision:
    """Parse lightweight LLM intent-gate response with strict YES/NO matching (docs/04 §7.3).

    Never performs fuzzy substring matching on multi-word sentences and never
    raises; any blank, ambiguous, or unparseable output conservatively yields
    ``allowed=False, reason="intent_unparseable", used_fallback=False``.
    """
    if raw_text is None:
        return IntentGateDecision(
            allowed=False,
            reason="intent_unparseable",
            raw_answer="",
            used_fallback=False,
        )

    raw_answer = raw_text.strip()
    if not raw_answer:
        return IntentGateDecision(
            allowed=False,
            reason="intent_unparseable",
            raw_answer="",
            used_fallback=False,
        )

    normalized = _normalize_intent_answer(raw_answer)
    if normalized == "YES":
        return IntentGateDecision(
            allowed=True,
            reason="intent_yes",
            raw_answer=raw_answer,
            used_fallback=False,
        )
    if normalized == "NO":
        return IntentGateDecision(
            allowed=False,
            reason="intent_no",
            raw_answer=raw_answer,
            used_fallback=False,
        )
    return IntentGateDecision(
        allowed=False,
        reason="intent_unparseable",
        raw_answer=raw_answer,
        used_fallback=False,
    )


__all__ = (
    "DEFAULT_MAX_TRACKED_GROUPS",
    "DEFAULT_MAX_TRACKED_USERS_PER_GROUP",
    "DEFAULT_STALE_TTL_SECONDS",
    "FollowupTracker",
    "build_intent_gate_prompt",
    "evaluate_followup_candidate",
    "is_meaningless_text",
    "parse_intent_gate_answer",
)
