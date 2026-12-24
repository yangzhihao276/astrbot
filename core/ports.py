"""Cross-layer structural protocols (Layer 1).

Depends only on Python 3.11+ standard library and ``core.models``.
All protocols intentionally omit runtime reflection decorators to preserve
zero-overhead hot paths.
"""

from __future__ import annotations

from typing import Protocol

from .models import GroupRecord, SenderIdentity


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


class TextPartLike(Protocol):
    """Static-typing-only protocol for host message parts exposing a ``.text`` property."""

    @property
    def text(self) -> str: ...


__all__ = (
    "GroupBufferPort",
    "IdentityLookupPort",
    "TextPartLike",
)
