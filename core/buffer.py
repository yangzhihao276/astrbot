"""Shared per-group ring buffer with bounded per-UMO incremental cursors (Layer 2).

Pure in-memory synchronous implementation using Python 3.11+ standard library
and ``core.models`` only (strictly zero ``astrbot`` imports and zero I/O).
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import Final

from .models import GroupRecord

_BOT_SENDER_ID: Final[str] = "__bot__"


class GroupRingBuffer:
    """Per-group shared ring buffer satisfying ``GroupBufferPort``.

    Features:
    - Strict isolation keyed by ``group_key`` (``<platform_id>:<group_id>``).
    - Bounded two-level LRU memory management for both groups (``max_groups``)
      and per-group UMO cursors (``max_cursors_per_group``).
    - Non-destructive reads with O(1) empty-delta fast exit and O(k) reversed
      early-stop scanning.
    - 1-second granularity default timestamp cache (bypassed whenever a custom
      ``clock`` or explicit ``timestamp`` is supplied).
    - Purely synchronous methods (no ``await``) for atomic updates under
      single-threaded ``asyncio``.
    """

    __slots__ = (
        "_buffers",
        "_cached_sec",
        "_cached_ts",
        "_clock",
        "_cursors",
        "_max_cursors_per_group",
        "_max_groups",
        "_max_size",
        "_seq_counters",
    )

    def __init__(
        self,
        max_size: int = 80,
        *,
        clock: Callable[[], str] | None = None,
        max_cursors_per_group: int = 512,
        max_groups: int = 1024,
    ) -> None:
        self._max_size: int = max(1, max_size)
        self._clock: Callable[[], str] | None = clock
        self._max_cursors_per_group: int = max(1, max_cursors_per_group)
        self._max_groups: int = max(1, max_groups)
        self._buffers: OrderedDict[str, deque[GroupRecord]] = OrderedDict()
        self._seq_counters: dict[str, int] = {}
        self._cursors: dict[str, OrderedDict[str, int]] = {}
        self._cached_sec: int | None = None
        self._cached_ts: str = ""

    @property
    def max_size(self) -> int:
        """Current per-group ring buffer capacity."""
        return self._max_size

    @property
    def max_cursors_per_group(self) -> int:
        """Maximum number of active UMO cursors retained per group."""
        return self._max_cursors_per_group

    @property
    def max_groups(self) -> int:
        """Maximum number of active groups retained globally."""
        return self._max_groups

    def _resolve_timestamp(self, timestamp: str | None) -> str:
        """Resolve an ``HH:MM:SS`` timestamp with 1-second caching for default clock."""
        if timestamp:
            return timestamp
        if self._clock is not None:
            return self._clock()
        now_sec = int(time.time())
        if now_sec != self._cached_sec:
            self._cached_sec = now_sec
            self._cached_ts = time.strftime("%H:%M:%S", time.localtime(now_sec))
        return self._cached_ts

    def _get_or_create_group(self, group_key: str) -> deque[GroupRecord]:
        """Touch or allocate a group buffer and enforce the global group LRU bound."""
        dq = self._buffers.get(group_key)
        if dq is not None:
            self._buffers.move_to_end(group_key)
            return dq
        new_dq: deque[GroupRecord] = deque(maxlen=self._max_size)
        self._buffers[group_key] = new_dq
        while len(self._buffers) > self._max_groups:
            evicted_key, _ = self._buffers.popitem(last=False)
            self._seq_counters.pop(evicted_key, None)
            self._cursors.pop(evicted_key, None)
        return new_dq

    def _set_cursor_max(self, group_key: str, umo: str, candidate_seq: int) -> None:
        """Advance ``umo`` cursor monotonically and enforce per-group cursor LRU bound."""
        if candidate_seq <= 0:
            return
        group_cursors = self._cursors.get(group_key)
        if group_cursors is None:
            new_cursors: OrderedDict[str, int] = OrderedDict()
            new_cursors[umo] = candidate_seq
            self._cursors[group_key] = new_cursors
            return
        prev = group_cursors.get(umo)
        if prev is not None:
            group_cursors.move_to_end(umo)
            if candidate_seq > prev:
                group_cursors[umo] = candidate_seq
            return
        group_cursors[umo] = candidate_seq
        while len(group_cursors) > self._max_cursors_per_group:
            group_cursors.popitem(last=False)

    def append_user_message(
        self,
        group_key: str,
        sender_id: str,
        sender_tag: str,
        content: str,
        umo: str,
        timestamp: str | None = None,
    ) -> int:
        """Append a group member's public message and return its monotonic ``seq``."""
        if not group_key or group_key.isspace():
            return 0
        dq = self._get_or_create_group(group_key)
        seq = self._seq_counters.get(group_key, 0) + 1
        self._seq_counters[group_key] = seq
        dq.append(
            GroupRecord(
                seq=seq,
                timestamp=self._resolve_timestamp(timestamp),
                sender_id=sender_id,
                sender_tag=sender_tag,
                is_bot=False,
                reply_to_tag="",
                content=content,
                umo=umo,
            )
        )
        return seq

    def append_bot_reply(
        self,
        group_key: str,
        umo: str,
        bot_name: str,
        reply_to_tag: str,
        content: str,
        timestamp: str | None = None,
    ) -> int:
        """Append a bot group reply and advance only the target ``umo`` cursor."""
        if not group_key or group_key.isspace():
            return 0
        dq = self._get_or_create_group(group_key)
        seq = self._seq_counters.get(group_key, 0) + 1
        self._seq_counters[group_key] = seq
        dq.append(
            GroupRecord(
                seq=seq,
                timestamp=self._resolve_timestamp(timestamp),
                sender_id=_BOT_SENDER_ID,
                sender_tag=bot_name,
                is_bot=True,
                reply_to_tag=reply_to_tag,
                content=content,
                umo=umo,
            )
        )
        self._set_cursor_max(group_key, umo, seq)
        return seq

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
        """Fetch unseen records for ``umo`` in ascending ``seq`` order and advance cursor."""
        if not group_key or group_key.isspace():
            return []

        dq = self._buffers.get(group_key)
        if dq is None:
            if exclude_seq is not None and exclude_seq > 0:
                self._get_or_create_group(group_key)
                self._set_cursor_max(group_key, umo, exclude_seq)
            return []

        self._buffers.move_to_end(group_key)
        group_cursors = self._cursors.get(group_key)
        last_seq: int | None = None
        if group_cursors is not None:
            last_seq = group_cursors.get(umo)
            if last_seq is not None:
                group_cursors.move_to_end(umo)

        if not dq:
            if exclude_seq is not None and exclude_seq > 0:
                self._set_cursor_max(group_key, umo, exclude_seq)
            return []

        collected: list[GroupRecord]
        if is_fresh_session or last_seq is None:
            limit = max(1, initial_inject)
            collected = []
            for record in reversed(dq):
                if record.seq == exclude_seq:
                    continue
                collected.append(record)
                if len(collected) >= limit:
                    break
        else:
            tail_seq = dq[-1].seq
            if tail_seq <= last_seq or (
                tail_seq == exclude_seq and (len(dq) == 1 or dq[-2].seq <= last_seq)
            ):
                if exclude_seq is not None and exclude_seq > last_seq and group_cursors is not None:
                    group_cursors[umo] = exclude_seq
                return []

            limit = max(1, max_inject)
            collected = []
            for record in reversed(dq):
                if record.seq <= last_seq:
                    break
                if record.seq == exclude_seq:
                    continue
                collected.append(record)
                if len(collected) >= limit:
                    break

        if collected:
            collected.reverse()
            latest_delta_seq = collected[-1].seq
        else:
            latest_delta_seq = 0

        new_cursor = max(last_seq or 0, latest_delta_seq, exclude_seq or 0)
        if new_cursor > 0:
            self._set_cursor_max(group_key, umo, new_cursor)

        return collected

    def reset_cursor(self, group_key: str, umo: str) -> None:
        """Clear the read cursor for ``(group_key, umo)`` so the next turn backfills."""
        if not group_key or group_key.isspace():
            return
        group_cursors = self._cursors.get(group_key)
        if group_cursors is None:
            return
        group_cursors.pop(umo, None)
        if not group_cursors:
            self._cursors.pop(group_key, None)

    def resize(self, new_max_size: int) -> None:
        """Resize per-group ring buffer capacity while preserving recent records."""
        clamped = max(1, new_max_size)
        if clamped == self._max_size:
            return
        self._max_size = clamped
        for key in self._buffers:
            self._buffers[key] = deque(self._buffers[key], maxlen=clamped)

    def peek_recent(self, group_key: str, limit: int = 5) -> list[GroupRecord]:
        """Return up to ``limit`` recent records in ascending ``seq`` order without side effects.

        Purely read-only: never allocates a bucket for an unknown ``group_key``, never
        mutates ``_buffers`` LRU ordering, and never reads or modifies ``_cursors`` or
        ``_seq_counters``.
        """
        if limit <= 0 or not group_key or group_key.isspace():
            return []
        dq = self._buffers.get(group_key)
        if not dq:
            return []
        if limit >= len(dq):
            return list(dq)
        collected: list[GroupRecord] = []
        for record in reversed(dq):
            collected.append(record)
            if len(collected) >= limit:
                break
        collected.reverse()
        return collected


__all__ = ("GroupRingBuffer",)
