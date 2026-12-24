"""Offline unit tests for ``core/identity.py`` (Wave 2 T2.1)."""

from __future__ import annotations

import pytest

from core.identity import IdentityResolver
from core.models import PluginSettings, SenderIdentity, UserProfile
from core.ports import IdentityLookupPort


def _make_settings() -> PluginSettings:
    return PluginSettings(
        partner_ids=("test_partner_uid_1", "test_partner_uid_2"),
        user_profiles={
            "test_partner_uid_2": UserProfile(
                alias="<PARTNER_ALT_ALIAS>",
                note="partner_profile_note",
            ),
            "test_known_uid_1": UserProfile(
                alias="<KNOWN_USER_1_ALIAS>",
                note="<KNOWN_USER_1_NOTE>",
            ),
            "test_known_uid_2": UserProfile(
                alias="<KNOWN_USER_2_ALIAS>",
                note="",
            ),
            "test_known_uid_3": UserProfile(
                alias="",
                note="note_only_member",
            ),
        },
    )


def test_partner_exact_hit_uses_o1_frozenset_and_trims_inputs() -> None:
    settings = _make_settings()
    resolver = IdentityResolver(settings)

    assert resolver._partner_ids is settings.partner_id_set  # pyright: ignore[reportPrivateUsage]
    assert isinstance(resolver._partner_ids, frozenset)  # pyright: ignore[reportPrivateUsage]
    assert resolver._user_profiles is settings.user_profiles  # pyright: ignore[reportPrivateUsage]

    identity = resolver.resolve("  test_partner_uid_1  ", "  <PARTNER_NICKNAME>  ")

    assert identity == SenderIdentity(
        user_id="test_partner_uid_1",
        nickname="<PARTNER_NICKNAME>",
        role="partner",
        alias="",
        note="",
    )
    assert identity.display_tag == "<PARTNER_NICKNAME>(伴侣)"


def test_partner_match_is_case_sensitive() -> None:
    resolver = IdentityResolver(_make_settings())

    identity = resolver.resolve("TEST_PARTNER_UID_1", "<PARTNER_NICKNAME>")

    assert identity.role == "member"
    assert identity.display_tag == "<PARTNER_NICKNAME>"


@pytest.mark.parametrize(
    ("impostor_id", "spoofed_nickname"),
    [
        ("test_impostor_uid_1", "<PARTNER_NICKNAME>"),
        ("test_impostor_uid_2", "test_partner_uid_1"),
        ("test_impostor_uid_3", "<PARTNER_NICKNAME>(伴侣)"),
        ("test_impostor_uid_4", "<KNOWN_USER_1_NICKNAME>"),
        ("test_impostor_uid_5", "<KNOWN_USER_1_ALIAS>"),
        ("test_impostor_uid_6", "test_known_uid_1"),
    ],
)
def test_anti_impersonation_never_grants_role_by_nickname(
    impostor_id: str,
    spoofed_nickname: str,
) -> None:
    resolver = IdentityResolver(_make_settings())

    identity = resolver.resolve(impostor_id, spoofed_nickname)

    assert identity.role == "member"
    assert identity.user_id == impostor_id
    assert identity.nickname == spoofed_nickname
    assert identity.alias == ""
    assert identity.note == ""
    assert identity.display_tag == spoofed_nickname
    assert resolver.lookup_display_tag(impostor_id, spoofed_nickname) == spoofed_nickname


def test_known_user_with_alias_and_note() -> None:
    resolver = IdentityResolver(_make_settings())

    identity = resolver.resolve("test_known_uid_1", "<KNOWN_USER_1_NICKNAME>")

    assert identity == SenderIdentity(
        user_id="test_known_uid_1",
        nickname="<KNOWN_USER_1_NICKNAME>",
        role="known",
        alias="<KNOWN_USER_1_ALIAS>",
        note="<KNOWN_USER_1_NOTE>",
    )
    assert identity.display_tag == "<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>)"


def test_known_user_with_alias_only() -> None:
    resolver = IdentityResolver(_make_settings())

    identity = resolver.resolve("test_known_uid_2", "<KNOWN_USER_2_NICKNAME>")

    assert identity == SenderIdentity(
        user_id="test_known_uid_2",
        nickname="<KNOWN_USER_2_NICKNAME>",
        role="known",
        alias="<KNOWN_USER_2_ALIAS>",
        note="",
    )
    assert identity.display_tag == "<KNOWN_USER_2_NICKNAME>(<KNOWN_USER_2_ALIAS>)"


def test_known_user_with_note_only() -> None:
    resolver = IdentityResolver(_make_settings())

    identity = resolver.resolve("test_known_uid_3", "<MEMBER_NICKNAME>")

    assert identity == SenderIdentity(
        user_id="test_known_uid_3",
        nickname="<MEMBER_NICKNAME>",
        role="known",
        alias="",
        note="note_only_member",
    )
    assert identity.display_tag == "<MEMBER_NICKNAME>"


def test_known_user_trims_profile_fields() -> None:
    settings = PluginSettings(
        user_profiles={
            "test_known_trim_uid": UserProfile(
                alias="  <KNOWN_USER_1_ALIAS>  ",
                note="  <KNOWN_USER_1_NOTE>  ",
            ),
        },
    )
    resolver = IdentityResolver(settings)

    identity = resolver.resolve("test_known_trim_uid", "<KNOWN_USER_1_NICKNAME>")

    assert identity.role == "known"
    assert identity.alias == "<KNOWN_USER_1_ALIAS>"
    assert identity.note == "<KNOWN_USER_1_NOTE>"
    assert identity.display_tag == "<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>)"


def test_partner_priority_over_user_profiles_retains_alias_and_note() -> None:
    resolver = IdentityResolver(_make_settings())

    identity = resolver.resolve("test_partner_uid_2", "<PARTNER_NICKNAME>")

    assert identity == SenderIdentity(
        user_id="test_partner_uid_2",
        nickname="<PARTNER_NICKNAME>",
        role="partner",
        alias="<PARTNER_ALT_ALIAS>",
        note="partner_profile_note",
    )
    assert identity.display_tag == "<PARTNER_NICKNAME>(伴侣)"
    assert resolver.lookup_display_tag("test_partner_uid_2", "<PARTNER_NICKNAME>") == (
        "<PARTNER_NICKNAME>(伴侣)"
    )


def test_ordinary_member_and_empty_settings() -> None:
    resolver = IdentityResolver(PluginSettings())

    identity = resolver.resolve("test_member_uid_1", "<MEMBER_NICKNAME>")

    assert identity == SenderIdentity(
        user_id="test_member_uid_1",
        nickname="<MEMBER_NICKNAME>",
        role="member",
        alias="",
        note="",
    )
    assert identity.display_tag == "<MEMBER_NICKNAME>"


@pytest.mark.parametrize(
    ("raw_uid", "raw_nick", "expected_tag"),
    [
        ("", "", "unknown"),
        ("   ", "   ", "unknown"),
        ("", "<MEMBER_NICKNAME>", "<MEMBER_NICKNAME>"),
        (" \t ", "  <MEMBER_NICKNAME>  ", "<MEMBER_NICKNAME>"),
        ("test_member_uid_1", "", "test_mem"),
        ("test_member_uid_1", "   ", "test_mem"),
        ("uid_short", "", "uid_shor"),
        ("u123", "", "u123"),
    ],
)
def test_empty_user_id_and_empty_nickname_fallbacks(
    raw_uid: str,
    raw_nick: str,
    expected_tag: str,
) -> None:
    resolver = IdentityResolver(_make_settings())

    identity = resolver.resolve(raw_uid, raw_nick)

    assert identity.role == "member"
    assert identity.user_id == raw_uid.strip()
    assert identity.nickname == raw_nick.strip()
    assert identity.display_tag == expected_tag
    assert resolver.lookup_display_tag(raw_uid, raw_nick) == expected_tag


def test_resolve_and_lookup_default_optional_arguments() -> None:
    resolver = IdentityResolver(_make_settings())

    partner = resolver.resolve("test_partner_uid_1")
    assert partner.role == "partner"
    assert partner.nickname == ""
    assert partner.display_tag == "test_par(伴侣)"
    assert resolver.lookup_display_tag("test_partner_uid_1") == "test_par(伴侣)"

    known = resolver.resolve("test_known_uid_1")
    assert known.role == "known"
    assert known.display_tag == "test_kno(<KNOWN_USER_1_ALIAS>)"
    assert resolver.lookup_display_tag("test_known_uid_1") == "test_kno(<KNOWN_USER_1_ALIAS>)"

    member = resolver.resolve("test_member_uid_1")
    assert member.role == "member"
    assert member.display_tag == "test_mem"
    assert resolver.lookup_display_tag("test_member_uid_1") == "test_mem"


@pytest.mark.parametrize(
    ("user_id", "fallback_name", "expected"),
    [
        ("test_partner_uid_1", "<PARTNER_NICKNAME>", "<PARTNER_NICKNAME>(伴侣)"),
        ("test_partner_uid_1", "", "test_par(伴侣)"),
        ("  test_partner_uid_2  ", "<PARTNER_NICKNAME>", "<PARTNER_NICKNAME>(伴侣)"),
        ("test_partner_uid_2", "", "test_par(伴侣)"),
        (
            "test_known_uid_1",
            "<KNOWN_USER_1_NICKNAME>",
            "<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>)",
        ),
        ("test_known_uid_1", "", "test_kno(<KNOWN_USER_1_ALIAS>)"),
        (
            "test_known_uid_2",
            "<KNOWN_USER_2_NICKNAME>",
            "<KNOWN_USER_2_NICKNAME>(<KNOWN_USER_2_ALIAS>)",
        ),
        ("test_known_uid_3", "<MEMBER_NICKNAME>", "<MEMBER_NICKNAME>"),
        ("test_known_uid_3", "", "test_kno"),
        ("test_member_uid_1", "<MEMBER_NICKNAME>", "<MEMBER_NICKNAME>"),
        ("test_member_uid_1", "", "test_mem"),
        ("", "<MEMBER_NICKNAME>", "<MEMBER_NICKNAME>"),
        ("", "", "unknown"),
    ],
)
def test_lookup_display_tag_matches_resolve_display_tag(
    user_id: str,
    fallback_name: str,
    expected: str,
) -> None:
    resolver = IdentityResolver(_make_settings())

    tag = resolver.lookup_display_tag(user_id, fallback_name)
    resolved = resolver.resolve(user_id, fallback_name)

    assert tag == expected
    assert tag == resolved.display_tag


def test_identity_lookup_port_conformance_and_slots() -> None:
    def _consume_port(port: IdentityLookupPort) -> tuple[SenderIdentity, str]:
        return (
            port.resolve("test_partner_uid_1", "<PARTNER_NICKNAME>"),
            port.lookup_display_tag("test_known_uid_1", "<KNOWN_USER_1_NICKNAME>"),
        )

    resolver = IdentityResolver(_make_settings())
    identity, tag = _consume_port(resolver)

    assert identity.role == "partner"
    assert tag == "<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>)"
    assert not hasattr(resolver, "__dict__")
    dynamic_attr = "unexpected_attr"
    with pytest.raises(AttributeError):
        setattr(resolver, dynamic_attr, 1)


def test_hot_reload_via_new_settings_instance_has_no_cross_talk() -> None:
    old_settings = PluginSettings(partner_ids=("test_partner_uid_1",))
    new_settings = PluginSettings(
        partner_ids=("test_partner_uid_2",),
        user_profiles={"test_partner_uid_1": UserProfile(alias="<KNOWN_USER_1_ALIAS>")},
    )

    old_resolver = IdentityResolver(old_settings)
    new_resolver = IdentityResolver(new_settings)

    assert old_resolver.resolve("test_partner_uid_1", "<PARTNER_NICKNAME>").role == "partner"
    assert old_resolver.resolve("test_partner_uid_2", "<MEMBER_NICKNAME>").role == "member"

    assert new_resolver.resolve("test_partner_uid_2", "<PARTNER_NICKNAME>").role == "partner"
    demoted = new_resolver.resolve("test_partner_uid_1", "<KNOWN_USER_1_NICKNAME>")
    assert demoted.role == "known"
    assert demoted.display_tag == "<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>)"
