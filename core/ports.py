"""Cross-layer structural protocols (Layer 1).

Depends only on Python 3.11+ standard library and ``core.models``.
All protocols intentionally omit runtime reflection decorators to preserve
zero-overhead hot paths.
"""

from __future__ import annotations

from typing import Protocol

from .models import FollowupState, GroupRecord, SenderIdentity


class IdentityLookupPort(Protocol):
    """Port for resolving sender identity and display tags by real platform ``user_id``."""

    def resolve(self, user_id: str, nickname: str = "") -> SenderIdentity:
        """Resolve sender identity strictly by real ``user_id`` (never by nickname)."""
        ...

    def lookup_display_tag(self, user_id: str, fallback_name: str = "") -> str:
        """Look up the canonical display tag for ``@`` mentions and group logs."""
        ...


class GroupBufferPort(Protocol):
    """Port for per-group shared ring buffer and per-UMO incremental cursors."""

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
        ...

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
        ...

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
        ...

    def reset_cursor(self, group_key: str, umo: str) -> None:
        """Clear the read cursor for ``(group_key, umo)`` so the next turn backfills."""
        ...

    def resize(self, new_max_size: int) -> None:
        """Resize per-group ring buffer capacity while preserving recent records."""
        ...

    def peek_recent(self, group_key: str, limit: int = 5) -> list[GroupRecord]:
        """Return up to ``limit`` recent records in ascending ``seq`` order without side effects.

        Must not create an empty bucket for an unknown ``group_key``, and must not
        read or mutate any per-UMO cursors.
        """
        ...


class FollowupTrackerPort(Protocol):
    """Port for per-(group, user) follow-up sticky window state tracking."""

    def get_state(self, group_key: str, sender_id: str) -> FollowupState | None:
        """Return active sticky window state, lazily evicting stale entries as ``None``."""
        ...

    def mark_bot_replied(
        self,
        group_key: str,
        sender_id: str,
        *,
        is_followup: bool,
    ) -> FollowupState:
        """Record a bot reply and refresh monotonic timestamp and consecutive turn count."""
        ...

    def clear_user(self, group_key: str, sender_id: str) -> None:
        """Clear sticky window state for a specific ``(group_key, sender_id)``."""
        ...

    def clear_group(self, group_key: str) -> None:
        """Clear all sticky window states belonging to ``group_key``."""
        ...

    def now(self) -> float:
        """Return current monotonic clock seconds (supports deterministic test clocks)."""
        ...


class TextPartLike(Protocol):
    """Static-typing-only protocol for host message parts exposing a ``.text`` property."""

    @property
    def text(self) -> str: ...


__all__ = (
    "FollowupTrackerPort",
    "GroupBufferPort",
    "IdentityLookupPort",
    "TextPartLike",
)
