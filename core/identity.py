"""Sender identity resolver strictly anchored to real platform ``user_id`` (Layer 2).

Depends only on Python 3.11+ standard library and ``core.models``.
Never imports ``astrbot`` and never grants privileged roles by nickname.
"""

from __future__ import annotations

from collections.abc import Mapping

from .models import PluginSettings, SenderIdentity, UserProfile


class IdentityResolver:
    """Resolve sender identity and display tags via O(1) ``user_id`` lookups.

    Structurally satisfies :class:`core.ports.IdentityLookupPort`.
    Priority order (strictly by trimmed ``user_id``, never by ``nickname``):

    1. ``user_id`` in ``settings.partner_id_set`` -> ``role="partner"``
       (retaining any ``alias``/``note`` from ``settings.user_profiles`` while
       always keeping ``role="partner"`` and ``display_tag=f"{base}(伴侣)"``).
    2. ``user_id`` in ``settings.user_profiles`` -> ``role="known"`` with
       profile ``alias`` and ``note``.
    3. Everything else (including empty/blank ``user_id``) -> ``role="member"``.
    """

    __slots__ = ("_partner_ids", "_user_profiles")

    _partner_ids: frozenset[str]
    _user_profiles: Mapping[str, UserProfile]

    def __init__(self, settings: PluginSettings) -> None:
        self._partner_ids = settings.partner_id_set
        self._user_profiles = settings.user_profiles

    def resolve(self, user_id: str, nickname: str = "") -> SenderIdentity:
        """Resolve sender identity strictly by real platform ``user_id``."""
        uid = user_id.strip() if user_id else ""
        nick = nickname.strip() if nickname else ""
        if not uid:
            return SenderIdentity(user_id="", nickname=nick, role="member")

        if uid in self._partner_ids:
            profile = self._user_profiles.get(uid)
            if profile is not None:
                return SenderIdentity(
                    user_id=uid,
                    nickname=nick,
                    role="partner",
                    alias=profile.alias.strip(),
                    note=profile.note.strip(),
                )
            return SenderIdentity(user_id=uid, nickname=nick, role="partner")

        profile = self._user_profiles.get(uid)
        if profile is not None:
            return SenderIdentity(
                user_id=uid,
                nickname=nick,
                role="known",
                alias=profile.alias.strip(),
                note=profile.note.strip(),
            )

        return SenderIdentity(user_id=uid, nickname=nick, role="member")

    def lookup_display_tag(self, user_id: str, fallback_name: str = "") -> str:
        """Look up the canonical display tag without allocating ``SenderIdentity``."""
        uid = user_id.strip() if user_id else ""
        fallback = fallback_name.strip() if fallback_name else ""
        if not uid:
            return fallback or "unknown"

        base = fallback or uid[:8]
        if uid in self._partner_ids:
            return f"{base}(伴侣)"

        profile = self._user_profiles.get(uid)
        if profile is not None:
            alias = profile.alias.strip()
            if alias:
                return f"{base}({alias})"

        return base


__all__ = ("IdentityResolver",)
