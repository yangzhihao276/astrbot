"""Offline unit tests for Layer 2 ``core/config.py``."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import pytest

import core.config as config_mod
from core.config import (
    FROZEN_CONFIG_KEYS,
    ConfigSnapshotCache,
    compute_config_fingerprint,
    is_group_enabled,
    parse_plugin_settings,
)
from core.models import DEFAULT_MEMBER_HINT, DEFAULT_PARTNER_HINT, PluginSettings, UserProfile

REPO_ROOT = Path(__file__).resolve().parent.parent
CONF_SCHEMA_FILE = REPO_ROOT / "_conf_schema.json"


class _FakeAstrBotConfig(Mapping[str, Any]):
    """Minimal duck-typed ``Mapping`` mimicking AstrBot's ``AstrBotConfig``."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)


def test_conf_schema_17_defaults_parse_to_exact_default_plugin_settings() -> None:
    """Injecting all 17 defaults from ``_conf_schema.json`` must yield ``PluginSettings()``."""
    raw_schema: object = json.loads(CONF_SCHEMA_FILE.read_text(encoding="utf-8"))
    assert isinstance(raw_schema, dict)
    schema = cast(dict[str, dict[str, Any]], raw_schema)

    assert tuple(schema.keys()) == FROZEN_CONFIG_KEYS
    assert len(FROZEN_CONFIG_KEYS) == 17

    defaults_payload: dict[str, Any] = {key: entry["default"] for key, entry in schema.items()}
    parsed = parse_plugin_settings(defaults_payload)

    assert parsed == PluginSettings()
    assert parsed.partner_ids == ()
    assert parsed.partner_id_set == frozenset()
    assert parsed.user_profiles == {}
    assert isinstance(parsed.user_profiles, MappingProxyType)
    assert parsed.bot_display_name == "助手"
    assert parsed.inject_identity_in_private is True


def test_none_empty_non_mapping_and_custom_mapping_inputs() -> None:
    """``parse_plugin_settings`` must accept None, {}, dirty non-mappings, and custom Mappings."""
    assert parse_plugin_settings(None) == PluginSettings()
    assert parse_plugin_settings({}) == PluginSettings()
    assert parse_plugin_settings(cast(Any, "not_a_mapping")) == PluginSettings()
    assert parse_plugin_settings(cast(Any, 12345)) == PluginSettings()

    fake_cfg = _FakeAstrBotConfig(
        {
            "enabled": "false",
            "buffer_max_size": "120",
            "bot_display_name": " <BOT_DISPLAY_NAME> ",
            "partner_ids": [" test_partner_uid_1 ", "test_partner_uid_1", "", 99],
            "user_profiles_json": json.dumps(
                {
                    "test_known_uid_1": {
                        "alias": "<KNOWN_USER_1_ALIAS>",
                        "note": "<KNOWN_USER_1_NOTE>",
                    }
                }
            ),
        }
    )
    parsed = parse_plugin_settings(fake_cfg)
    assert parsed.enabled is False
    assert parsed.buffer_max_size == 120
    assert parsed.bot_display_name == "<BOT_DISPLAY_NAME>"
    assert parsed.partner_ids == ("test_partner_uid_1",)
    assert parsed.partner_id_set == frozenset({"test_partner_uid_1"})
    assert parsed.user_profiles["test_known_uid_1"] == UserProfile(
        alias="<KNOWN_USER_1_ALIAS>",
        note="<KNOWN_USER_1_NOTE>",
    )


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        (True, True),
        (False, False),
        ("true", True),
        ("TRUE", True),
        (" 1 ", True),
        ("Yes", True),
        ("false", False),
        ("FALSE", False),
        (" 0 ", False),
        ("No", False),
        (0, True),
        (1, True),
        (None, True),
        ("", True),
        ("maybe", True),
        ([], True),
    ],
)
def test_boolean_fields_parsing_and_dirty_fallback(raw_value: object, expected: bool) -> None:
    """All 5 boolean keys must support bool + case-insensitive strings and safely fall back."""
    bool_keys = (
        "enabled",
        "record_bot_replies",
        "strip_builtin_group_context",
        "inject_identity_reminder",
        "inject_identity_in_private",
    )
    payload: dict[str, Any] = {key: raw_value for key in bool_keys}
    parsed = parse_plugin_settings(payload)
    for key in bool_keys:
        assert getattr(parsed, key) is expected


def test_integer_fields_bool_rejection_and_cascading_bounds() -> None:
    """Integer keys must reject booleans/floats/bad strings and clamp cascading bounds."""
    bool_rejected = parse_plugin_settings(
        {
            "buffer_max_size": True,
            "max_inject_messages": False,
            "initial_inject_messages": True,
            "max_chars_per_message": False,
        }
    )
    assert bool_rejected.buffer_max_size == 80
    assert bool_rejected.max_inject_messages == 25
    assert bool_rejected.initial_inject_messages == 15
    assert bool_rejected.max_chars_per_message == 160

    dirty_types = parse_plugin_settings(
        {
            "buffer_max_size": 12.5,
            "max_inject_messages": "12.5",
            "initial_inject_messages": "1_000",
            "max_chars_per_message": "9" * 5000,
        }
    )
    assert dirty_types.buffer_max_size == 80
    assert dirty_types.max_inject_messages == 25
    assert dirty_types.initial_inject_messages == 15
    assert dirty_types.max_chars_per_message == 160

    low_clamped = parse_plugin_settings(
        {
            "buffer_max_size": -5,
            "max_inject_messages": 0,
            "initial_inject_messages": "-10",
            "max_chars_per_message": 5,
        }
    )
    assert low_clamped.buffer_max_size == 10
    assert low_clamped.max_inject_messages == 1
    assert low_clamped.initial_inject_messages == 1
    assert low_clamped.max_chars_per_message == 20

    high_clamped = parse_plugin_settings(
        {
            "buffer_max_size": "+9999",
            "max_inject_messages": 9999,
            "initial_inject_messages": "9999",
            "max_chars_per_message": 9999,
        }
    )
    assert high_clamped.buffer_max_size == 500
    assert high_clamped.max_inject_messages == 500
    assert high_clamped.initial_inject_messages == 500
    assert high_clamped.max_chars_per_message == 2000

    cascading_small_buffer = parse_plugin_settings(
        {
            "buffer_max_size": 12,
            "max_inject_messages": "invalid",
            "initial_inject_messages": True,
        }
    )
    assert cascading_small_buffer.buffer_max_size == 12
    assert cascading_small_buffer.max_inject_messages == 12
    assert cascading_small_buffer.initial_inject_messages == 12

    cascading_small_max_inject = parse_plugin_settings(
        {
            "buffer_max_size": 100,
            "max_inject_messages": 5,
            "initial_inject_messages": 20,
        }
    )
    assert cascading_small_max_inject.buffer_max_size == 100
    assert cascading_small_max_inject.max_inject_messages == 5
    assert cascading_small_max_inject.initial_inject_messages == 5


def test_non_empty_string_and_list_fields_sanitization() -> None:
    """String and list fields must trim, filter invalid elements, deduplicate, and fall back."""
    fallback_strings = parse_plugin_settings(
        {
            "bot_display_name": "   ",
            "partner_label": 123,
            "partner_hint": None,
            "member_hint": ["not", "str"],
        }
    )
    assert fallback_strings.bot_display_name == "助手"
    assert fallback_strings.partner_label == "亲密伴侣"
    assert fallback_strings.partner_hint == DEFAULT_PARTNER_HINT
    assert fallback_strings.member_hint == DEFAULT_MEMBER_HINT

    custom_strings = parse_plugin_settings(
        {
            "bot_display_name": "  <BOT_DISPLAY_NAME>  ",
            "partner_label": "  挚爱  ",
            "partner_hint": "  custom partner hint  ",
            "member_hint": "  custom member hint  ",
        }
    )
    assert custom_strings.bot_display_name == "<BOT_DISPLAY_NAME>"
    assert custom_strings.partner_label == "挚爱"
    assert custom_strings.partner_hint == "custom partner hint"
    assert custom_strings.member_hint == "custom member hint"

    cleaned_lists = parse_plugin_settings(
        {
            "partner_ids": [
                " test_partner_uid_1 ",
                "test_partner_uid_2",
                "test_partner_uid_1",
                "",
                "   ",
                123,
                None,
                True,
            ],
            "group_whitelist": (" <GROUP_ID_A> ", "<GROUP_ID_A>", 456),
            "group_blacklist": {"<GROUP_ID_B>", "  ", None},
        }
    )
    assert cleaned_lists.partner_ids == ("test_partner_uid_1", "test_partner_uid_2")
    assert cleaned_lists.partner_id_set == frozenset({"test_partner_uid_1", "test_partner_uid_2"})
    assert cleaned_lists.group_whitelist == ("<GROUP_ID_A>",)
    assert cleaned_lists.group_whitelist_set == frozenset({"<GROUP_ID_A>"})
    assert cleaned_lists.group_blacklist == ("<GROUP_ID_B>",)
    assert cleaned_lists.group_blacklist_set == frozenset({"<GROUP_ID_B>"})

    dirty_lists = parse_plugin_settings(
        {
            "partner_ids": "test_partner_uid_1",
            "group_whitelist": {"<GROUP_ID_A>": True},
            "group_blacklist": 999,
        }
    )
    assert dirty_lists.partner_ids == ()
    assert dirty_lists.group_whitelist == ()
    assert dirty_lists.group_blacklist == ()


def test_user_profiles_json_parsing_and_graceful_degradation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """``user_profiles_json`` must degrade safely on syntax/root/entry errors without raising."""
    with caplog.at_level(logging.WARNING, logger="core.config"):
        bad_json = parse_plugin_settings({"user_profiles_json": "{not valid json"})
        assert bad_json.user_profiles == {}
        assert isinstance(bad_json.user_profiles, MappingProxyType)
        assert any("Invalid JSON" in rec.message for rec in caplog.records)
        assert all("{not valid json" not in rec.message for rec in caplog.records)

    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="core.config"):
        array_root = parse_plugin_settings({"user_profiles_json": "[1, 2, 3]"})
        assert array_root.user_profiles == {}
        assert any("JSON object" in rec.message for rec in caplog.records)

    for empty_or_dirty in ("", "   ", "{}", None, 123, ["a"]):
        parsed = parse_plugin_settings({"user_profiles_json": empty_or_dirty})
        assert parsed.user_profiles == {}
        assert isinstance(parsed.user_profiles, MappingProxyType)

    mixed_json = json.dumps(
        {
            " test_known_uid_1 ": {
                "alias": " <KNOWN_USER_1_ALIAS> ",
                "note": " <KNOWN_USER_1_NOTE> ",
            },
            "test_known_uid_alias_only": {"alias": "<KNOWN_USER_2_ALIAS>"},
            "test_known_uid_note_only": {"alias": 123, "note": "群内熟人"},
            "test_empty_both": {"alias": "  ", "note": ""},
            "test_missing_both": {},
            "test_bad_entry": "not_a_dict",
            "   ": {"alias": "blank_key"},
        }
    )
    mixed = parse_plugin_settings({"user_profiles_json": mixed_json})
    assert set(mixed.user_profiles.keys()) == {
        "test_known_uid_1",
        "test_known_uid_alias_only",
        "test_known_uid_note_only",
    }
    assert mixed.user_profiles["test_known_uid_1"] == UserProfile(
        alias="<KNOWN_USER_1_ALIAS>",
        note="<KNOWN_USER_1_NOTE>",
    )
    assert mixed.user_profiles["test_known_uid_alias_only"] == UserProfile(
        alias="<KNOWN_USER_2_ALIAS>",
        note="",
    )
    assert mixed.user_profiles["test_known_uid_note_only"] == UserProfile(
        alias="",
        note="群内熟人",
    )

    pre_parsed_mapping = parse_plugin_settings(
        {
            "user_profiles_json": {
                123: {"alias": "non_str_key"},
                "test_known_uid_1": {"alias": "<KNOWN_USER_1_ALIAS>", "note": ""},
                "test_empty_entry": {"alias": "", "note": "  "},
            }
        }
    )
    assert list(pre_parsed_mapping.user_profiles.keys()) == ["test_known_uid_1"]
    assert isinstance(pre_parsed_mapping.user_profiles, MappingProxyType)


def test_is_group_enabled_o1_short_circuit_and_blacklist_priority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``is_group_enabled`` must short-circuit on empty lists and prioritize blacklist."""

    def _forbidden_make_group_key(platform_id: str, group_id: str) -> str:
        raise AssertionError(
            f"make_group_key should not be called on O(1) fast path: {platform_id}:{group_id}"
        )

    monkeypatch.setattr(config_mod, "make_group_key", _forbidden_make_group_key)

    default_settings = PluginSettings()
    assert is_group_enabled(default_settings, "qq_official", "<GROUP_ID_A>") is True
    assert is_group_enabled(default_settings, "qq_official", "") is False
    assert is_group_enabled(default_settings, "qq_official", "   ") is False

    disabled_settings = PluginSettings(
        enabled=False,
        group_whitelist=("<GROUP_ID_A>",),
    )
    assert is_group_enabled(disabled_settings, "qq_official", "<GROUP_ID_A>") is False

    monkeypatch.undo()

    whitelist_only = PluginSettings(
        group_whitelist=("<GROUP_ID_A>", "qq_official:<GROUP_ID_B>", "default:<GROUP_ID_C>"),
    )
    assert is_group_enabled(whitelist_only, "qq_official", "<GROUP_ID_A>") is True
    assert is_group_enabled(whitelist_only, "other_plat", " <GROUP_ID_A> ") is True
    assert is_group_enabled(whitelist_only, "qq_official", "<GROUP_ID_B>") is True
    assert is_group_enabled(whitelist_only, "other_plat", "<GROUP_ID_B>") is False
    assert is_group_enabled(whitelist_only, "", "<GROUP_ID_C>") is True
    assert is_group_enabled(whitelist_only, "qq_official", "<GROUP_ID_X>") is False

    blacklist_only = PluginSettings(
        group_blacklist=("<GROUP_ID_A>", "qq_official:<GROUP_ID_B>"),
    )
    assert is_group_enabled(blacklist_only, "qq_official", "<GROUP_ID_A>") is False
    assert is_group_enabled(blacklist_only, "other_plat", "<GROUP_ID_A>") is False
    assert is_group_enabled(blacklist_only, "qq_official", "<GROUP_ID_B>") is False
    assert is_group_enabled(blacklist_only, "other_plat", "<GROUP_ID_B>") is True
    assert is_group_enabled(blacklist_only, "qq_official", "<GROUP_ID_X>") is True

    both_lists = PluginSettings(
        group_whitelist=("<GROUP_ID_A>", "<GROUP_ID_B>"),
        group_blacklist=("qq_official:<GROUP_ID_A>", "<GROUP_ID_B>"),
    )
    assert is_group_enabled(both_lists, "qq_official", "<GROUP_ID_A>") is False
    assert is_group_enabled(both_lists, "other_plat", "<GROUP_ID_A>") is True
    assert is_group_enabled(both_lists, "qq_official", "<GROUP_ID_B>") is False


class _UnhashableDirtyObject:
    __hash__ = None  # type: ignore[assignment]


def test_config_snapshot_cache_hits_and_precise_invalidation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ConfigSnapshotCache`` must skip ``json.loads`` on hit and invalidate on any mutation."""
    cache = ConfigSnapshotCache()
    assert not hasattr(cache, "__dict__"), "ConfigSnapshotCache must define __slots__"

    loads_calls = 0
    real_loads = json.loads

    def _counting_loads(s: str, *args: Any, **kwargs: Any) -> Any:
        nonlocal loads_calls
        loads_calls += 1
        return real_loads(s, *args, **kwargs)

    monkeypatch.setattr(config_mod.json, "loads", _counting_loads)

    raw: dict[str, Any] = {
        "enabled": True,
        "buffer_max_size": 80,
        "partner_ids": ["test_partner_uid_1"],
        "user_profiles_json": json.dumps(
            {"test_known_uid_1": {"alias": "<KNOWN_USER_1_ALIAS>", "note": "群友"}}
        ),
        "group_whitelist": [],
        "group_blacklist": [],
    }

    s1, changed1 = cache.get_or_parse(raw)
    assert changed1 is True
    assert loads_calls == 1
    assert s1.partner_ids == ("test_partner_uid_1",)

    s2, changed2 = cache.get_or_parse(raw)
    assert changed2 is False
    assert s2 is s1
    assert loads_calls == 1

    # Extra key outside the 17 frozen keys must not trigger reparsing.
    raw["unrelated_host_meta"] = {"version": 2}
    s2b, changed2b = cache.get_or_parse(raw)
    assert changed2b is False
    assert s2b is s1
    assert loads_calls == 1

    # Scalar change invalidates cache.
    raw["buffer_max_size"] = 100
    s3, changed3 = cache.get_or_parse(raw)
    assert changed3 is True
    assert s3 is not s1
    assert s3.buffer_max_size == 100
    assert loads_calls == 2

    # In-place list mutation (list.append) invalidates cache immediately.
    raw["partner_ids"].append("test_partner_uid_2")
    s4, changed4 = cache.get_or_parse(raw)
    assert changed4 is True
    assert s4.partner_ids == ("test_partner_uid_1", "test_partner_uid_2")
    assert s4.partner_id_set == frozenset({"test_partner_uid_1", "test_partner_uid_2"})
    assert loads_calls == 3

    # user_profiles_json string mutation invalidates cache.
    raw["user_profiles_json"] = json.dumps(
        {"test_known_uid_2": {"alias": "<KNOWN_USER_2_ALIAS>", "note": "熟人"}}
    )
    s5, changed5 = cache.get_or_parse(raw)
    assert changed5 is True
    assert "test_known_uid_2" in s5.user_profiles
    assert "test_known_uid_1" not in s5.user_profiles
    assert loads_calls == 4

    # Pre-parsed nested dict mutation also invalidates cache.
    nested_profiles: dict[str, dict[str, str]] = {
        "test_known_uid_1": {"alias": "alias_v1", "note": "note_v1"}
    }
    raw["user_profiles_json"] = nested_profiles
    s6, changed6 = cache.get_or_parse(raw)
    assert changed6 is True
    assert s6.user_profiles["test_known_uid_1"].alias == "alias_v1"

    nested_profiles["test_known_uid_1"]["alias"] = "alias_v2"
    s7, changed7 = cache.get_or_parse(raw)
    assert changed7 is True
    assert s7.user_profiles["test_known_uid_1"].alias == "alias_v2"


def test_fingerprint_distinguishes_bool_vs_int_and_survives_dirty_unhashables() -> None:
    """Fingerprints must avoid bool/int collisions and safely hash unhashable or cyclic dirt."""
    fp_bool_true = compute_config_fingerprint({"buffer_max_size": True})
    fp_int_one = compute_config_fingerprint({"buffer_max_size": 1})
    fp_float_one = compute_config_fingerprint({"buffer_max_size": 1.0})
    assert fp_bool_true != fp_int_one
    assert fp_int_one != fp_float_one
    assert fp_bool_true != fp_float_one

    cache = ConfigSnapshotCache()
    s_int, changed_int = cache.get_or_parse({"buffer_max_size": 1})
    assert changed_int is True
    assert s_int.buffer_max_size == 10

    s_bool, changed_bool = cache.get_or_parse({"buffer_max_size": True})
    assert changed_bool is True
    assert s_bool.buffer_max_size == 80

    # Unhashable custom object, cyclic list, and NaN must never raise TypeError/RecursionError.
    cyclic_list: list[Any] = []
    cyclic_list.append(cyclic_list)
    dirty_raw: dict[str, Any] = {
        "partner_ids": [_UnhashableDirtyObject(), "test_partner_uid_1"],
        "group_whitelist": cyclic_list,
        "buffer_max_size": float("nan"),
        "user_profiles_json": {1: _UnhashableDirtyObject()},
    }
    fp_dirty = compute_config_fingerprint(dirty_raw)
    assert isinstance(fp_dirty, tuple)
    assert isinstance(hash(fp_dirty), int)

    s_dirty_1, changed_d1 = cache.get_or_parse(dirty_raw)
    assert changed_d1 is True
    assert s_dirty_1.partner_ids == ("test_partner_uid_1",)
    assert s_dirty_1.buffer_max_size == 80

    s_dirty_2, changed_d2 = cache.get_or_parse(dirty_raw)
    assert changed_d2 is False
    assert s_dirty_2 is s_dirty_1
