"""Strongly typed plugin configuration parser, fingerprint cache, and group filter (Layer 2).

Depends only on Python 3.11+ standard library and ``core.models``.
Never raises unhandled exceptions on malformed or dirty host configuration inputs.
"""

from __future__ import annotations

import json
import logging
import math
from collections.abc import Callable, Iterable, Mapping
from types import MappingProxyType
from typing import Any, Final, cast

from .models import (
    DEFAULT_MEMBER_HINT,
    DEFAULT_PARTNER_HINT,
    PluginSettings,
    UserProfile,
    make_group_key,
)

logger = logging.getLogger(__name__)

FROZEN_CONFIG_KEYS: Final[tuple[str, ...]] = (
    "enabled",
    "buffer_max_size",
    "max_inject_messages",
    "initial_inject_messages",
    "max_chars_per_message",
    "record_bot_replies",
    "bot_display_name",
    "strip_builtin_group_context",
    "inject_identity_reminder",
    "inject_identity_in_private",
    "partner_ids",
    "partner_label",
    "partner_hint",
    "member_hint",
    "user_profiles_json",
    "group_whitelist",
    "group_blacklist",
)

_TRUE_STRINGS: Final[frozenset[str]] = frozenset({"true", "1", "yes"})
_FALSE_STRINGS: Final[frozenset[str]] = frozenset({"false", "0", "no"})
_EMPTY_USER_PROFILES: Final[Mapping[str, UserProfile]] = MappingProxyType({})
_DEFAULT_SETTINGS: Final[PluginSettings] = PluginSettings()

_MISSING: Final[object] = object()
_BOOL_TRUE: Final[object] = object()
_BOOL_FALSE: Final[object] = object()
_LIST_TAG: Final[object] = object()
_TUPLE_TAG: Final[object] = object()
_FLOAT_TAG: Final[object] = object()
_MAPPING_TAG: Final[object] = object()
_UNHASHABLE_TAG: Final[object] = object()
_CYCLE_TAG: Final[object] = object()
_DEPTH_LIMIT_TAG: Final[object] = object()
_NAN_MARKER: Final[object] = object()
_EMPTY_LIST_FP: Final[tuple[object, tuple[object, ...]]] = (_LIST_TAG, ())
_EMPTY_TUPLE_FP: Final[tuple[object, tuple[object, ...]]] = (_TUPLE_TAG, ())
_EMPTY_CONFIG_FINGERPRINT: Final[tuple[object, ...]] = (_MISSING,) * len(FROZEN_CONFIG_KEYS)
_MAX_FREEZE_DEPTH: Final[int] = 16


def _parse_bool(raw: object, default: bool) -> bool:
    """Parse bool or case-insensitive truthy/falsy string; fall back to ``default``."""
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        normalized = raw.strip().lower()
        if normalized in _TRUE_STRINGS:
            return True
        if normalized in _FALSE_STRINGS:
            return False
    return default


def _parse_int(raw: object, default: int, min_val: int, max_val: int) -> int:
    """Parse int or pure ASCII integer string, rejecting ``bool``, then clamp to bounds."""
    value: int
    if isinstance(raw, bool):
        value = default
    elif isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        stripped = raw.strip()
        digits = stripped[1:] if stripped[:1] in "+-" else stripped
        if digits and digits.isascii() and digits.isdigit():
            try:
                value = int(stripped)
            except ValueError:
                value = default
        else:
            value = default
    else:
        value = default

    if value < min_val:
        return min_val
    if value > max_val:
        return max_val
    return value


def _parse_non_empty_str(raw: object, default: str) -> str:
    """Accept a stripped non-empty ``str``; fall back to ``default`` otherwise."""
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped:
            return stripped
    return default


def _parse_str_tuple(raw: object) -> tuple[str, ...]:
    """Extract deduplicated, trimmed non-empty strings from list/tuple/set inputs."""
    if not isinstance(raw, list | tuple | set | frozenset):
        return ()
    items = cast(Iterable[object], raw)
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            continue
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return tuple(result)


def _parse_user_profiles(raw: object) -> Mapping[str, UserProfile]:
    """Parse ``user_profiles_json`` (JSON string or Mapping) with graceful degradation."""
    raw_mapping: Mapping[object, object]
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return _EMPTY_USER_PROFILES
        try:
            decoded: object = json.loads(stripped)
        except (json.JSONDecodeError, ValueError, RecursionError):
            logger.warning(
                "Invalid JSON in user_profiles_json; falling back to empty user profiles."
            )
            return _EMPTY_USER_PROFILES
        if not isinstance(decoded, dict):
            logger.warning(
                "user_profiles_json root must be a JSON object; "
                "falling back to empty user profiles."
            )
            return _EMPTY_USER_PROFILES
        raw_mapping = cast(Mapping[object, object], decoded)
    elif isinstance(raw, Mapping):
        raw_mapping = cast(Mapping[object, object], raw)
    else:
        return _EMPTY_USER_PROFILES

    profiles: dict[str, UserProfile] = {}
    for raw_uid, raw_entry in raw_mapping.items():
        if not isinstance(raw_uid, str):
            continue
        uid = raw_uid.strip()
        if not uid or not isinstance(raw_entry, Mapping):
            continue
        entry = cast(Mapping[object, object], raw_entry)
        raw_alias = entry.get("alias")
        alias = raw_alias.strip() if isinstance(raw_alias, str) else ""
        raw_note = entry.get("note")
        note = raw_note.strip() if isinstance(raw_note, str) else ""
        if not alias and not note:
            continue
        profiles[uid] = UserProfile(alias=alias, note=note)

    if not profiles:
        return _EMPTY_USER_PROFILES
    return MappingProxyType(profiles)


def _as_mapping(raw: object) -> Mapping[str, Any] | None:
    """Return ``raw`` when it is a non-empty ``Mapping``, else ``None``."""
    if isinstance(raw, Mapping) and raw:
        return cast(Mapping[str, Any], raw)
    return None


def parse_plugin_settings(raw_config: Mapping[str, Any] | None) -> PluginSettings:
    """Parse a raw host configuration mapping into an immutable ``PluginSettings`` snapshot."""
    mapping = _as_mapping(raw_config)
    if mapping is None:
        return _DEFAULT_SETTINGS

    buffer_max_size = _parse_int(mapping.get("buffer_max_size"), 80, 10, 500)
    max_inject_messages = _parse_int(mapping.get("max_inject_messages"), 25, 1, buffer_max_size)
    initial_inject_messages = _parse_int(
        mapping.get("initial_inject_messages"), 15, 1, max_inject_messages
    )
    max_chars_per_message = _parse_int(mapping.get("max_chars_per_message"), 160, 20, 2000)

    return PluginSettings(
        enabled=_parse_bool(mapping.get("enabled"), True),
        buffer_max_size=buffer_max_size,
        max_inject_messages=max_inject_messages,
        initial_inject_messages=initial_inject_messages,
        max_chars_per_message=max_chars_per_message,
        record_bot_replies=_parse_bool(mapping.get("record_bot_replies"), True),
        bot_display_name=_parse_non_empty_str(mapping.get("bot_display_name"), "助手"),
        strip_builtin_group_context=_parse_bool(mapping.get("strip_builtin_group_context"), True),
        inject_identity_reminder=_parse_bool(mapping.get("inject_identity_reminder"), True),
        inject_identity_in_private=_parse_bool(mapping.get("inject_identity_in_private"), True),
        partner_ids=_parse_str_tuple(mapping.get("partner_ids")),
        partner_label=_parse_non_empty_str(mapping.get("partner_label"), "亲密伴侣"),
        partner_hint=_parse_non_empty_str(mapping.get("partner_hint"), DEFAULT_PARTNER_HINT),
        member_hint=_parse_non_empty_str(mapping.get("member_hint"), DEFAULT_MEMBER_HINT),
        user_profiles=_parse_user_profiles(mapping.get("user_profiles_json")),
        group_whitelist=_parse_str_tuple(mapping.get("group_whitelist")),
        group_blacklist=_parse_str_tuple(mapping.get("group_blacklist")),
    )


def _freeze_complex_value(value: object, depth: int, seen: set[int] | None) -> object:
    """Recursively freeze nested/non-scalar dirty values with cycle and depth guards."""
    if value is None or value is _MISSING:
        return value
    vt: type[object] = type(value)
    if vt is str or vt is int:
        return value
    if vt is bool:
        return _BOOL_TRUE if value else _BOOL_FALSE
    if vt is float:
        fval = cast(float, value)
        return (_FLOAT_TAG, _NAN_MARKER) if math.isnan(fval) else (_FLOAT_TAG, fval)
    obj_id = id(value)
    if depth >= _MAX_FREEZE_DEPTH:
        return (_DEPTH_LIMIT_TAG, vt, obj_id)

    if isinstance(value, list | tuple | set | frozenset | Mapping):
        if seen is None:
            seen = {obj_id}
        elif obj_id in seen:
            return (_CYCLE_TAG, vt, obj_id)
        else:
            seen.add(obj_id)

        next_depth = depth + 1
        try:
            if vt is list:
                items = cast(list[object], value)
                if not items:
                    return _EMPTY_LIST_FP
                return (
                    _LIST_TAG,
                    tuple(
                        item if type(item) is str else _freeze_complex_value(item, next_depth, seen)
                        for item in items
                    ),
                )
            if vt is tuple:
                items_t = cast(tuple[object, ...], value)
                if not items_t:
                    return _EMPTY_TUPLE_FP
                return (
                    _TUPLE_TAG,
                    tuple(
                        item if type(item) is str else _freeze_complex_value(item, next_depth, seen)
                        for item in items_t
                    ),
                )
            if isinstance(value, list):
                sub_list = cast(list[object], value)
                return (
                    vt,
                    tuple(
                        item if type(item) is str else _freeze_complex_value(item, next_depth, seen)
                        for item in sub_list
                    ),
                )
            if isinstance(value, tuple):
                sub_tuple = cast(tuple[object, ...], value)
                return (
                    vt,
                    tuple(
                        item if type(item) is str else _freeze_complex_value(item, next_depth, seen)
                        for item in sub_tuple
                    ),
                )
            if isinstance(value, set | frozenset):
                items_s = cast(Iterable[object], value)
                return (
                    vt,
                    frozenset(
                        item if type(item) is str else _freeze_complex_value(item, next_depth, seen)
                        for item in items_s
                    ),
                )
            raw_map = cast(Mapping[object, object], value)
            return (
                _MAPPING_TAG,
                frozenset(
                    (
                        k if type(k) is str else _freeze_complex_value(k, next_depth, seen),
                        v if type(v) is str else _freeze_complex_value(v, next_depth, seen),
                    )
                    for k, v in raw_map.items()
                ),
            )
        finally:
            seen.discard(obj_id)

    try:
        hash(value)
    except Exception:
        return (_UNHASHABLE_TAG, vt, obj_id)
    return (vt, value)


def _freeze_str_list(items: list[Any]) -> object:
    """Fast-path list freezer: zero recursion and zero cycle-set when all elements are ``str``."""
    for item in items:
        if type(item) is not str:
            return _freeze_complex_value(items, 0, None)
    return (_LIST_TAG, tuple(items))


def _freeze_value(value: Any) -> object:
    """Convert an arbitrary config value into a type-safe, hashable fingerprint token."""
    if value is None or value is _MISSING:
        return value
    if value is True:
        return _BOOL_TRUE
    if value is False:
        return _BOOL_FALSE
    obj: object = value
    vt = type(obj)
    if vt is str or vt is int:
        return value
    if vt is list:
        if not value:
            return _EMPTY_LIST_FP
        if len(value) == 1 and type(value[0]) is str:
            return (_LIST_TAG, (value[0],))
        return _freeze_str_list(value)
    return _freeze_complex_value(value, 0, None)


def _fingerprint_from_get(get: Callable[[str, object], Any]) -> tuple[object, ...]:
    """Unrolled 17-key fingerprint extraction via a mapping's bound ``get`` method."""
    _type = type
    _int = int
    _str = str
    _list = list
    _missing = _MISSING
    _b_true = _BOOL_TRUE
    _b_false = _BOOL_FALSE
    _empty_list = _EMPTY_LIST_FP
    _list_tag = _LIST_TAG

    v0 = get("enabled", _missing)
    v1 = get("buffer_max_size", _missing)
    v2 = get("max_inject_messages", _missing)
    v3 = get("initial_inject_messages", _missing)
    v4 = get("max_chars_per_message", _missing)
    v5 = get("record_bot_replies", _missing)
    v6 = get("bot_display_name", _missing)
    v7 = get("strip_builtin_group_context", _missing)
    v8 = get("inject_identity_reminder", _missing)
    v9 = get("inject_identity_in_private", _missing)
    v10 = get("partner_ids", _missing)
    v11 = get("partner_label", _missing)
    v12 = get("partner_hint", _missing)
    v13 = get("member_hint", _missing)
    v14 = get("user_profiles_json", _missing)
    v15 = get("group_whitelist", _missing)
    v16 = get("group_blacklist", _missing)

    v10_obj: object = v10
    if _type(v10_obj) is _list:
        if not v10:
            f10: object = _empty_list
        elif len(v10) == 1 and _type(v10[0]) is _str:
            f10 = (_list_tag, (v10[0],))
        else:
            f10 = _freeze_str_list(v10)
    else:
        f10 = _freeze_value(v10)

    v15_obj: object = v15
    if _type(v15_obj) is _list:
        if not v15:
            f15: object = _empty_list
        elif len(v15) == 1 and _type(v15[0]) is _str:
            f15 = (_list_tag, (v15[0],))
        else:
            f15 = _freeze_str_list(v15)
    else:
        f15 = _freeze_value(v15)

    v16_obj: object = v16
    if _type(v16_obj) is _list:
        if not v16:
            f16: object = _empty_list
        elif len(v16) == 1 and _type(v16[0]) is _str:
            f16 = (_list_tag, (v16[0],))
        else:
            f16 = _freeze_str_list(v16)
    else:
        f16 = _freeze_value(v16)

    return (
        _b_true if v0 is True else (_b_false if v0 is False else _freeze_value(v0)),
        v1 if _type(v1) is _int else _freeze_value(v1),
        v2 if _type(v2) is _int else _freeze_value(v2),
        v3 if _type(v3) is _int else _freeze_value(v3),
        v4 if _type(v4) is _int else _freeze_value(v4),
        _b_true if v5 is True else (_b_false if v5 is False else _freeze_value(v5)),
        v6 if _type(v6) is _str else _freeze_value(v6),
        _b_true if v7 is True else (_b_false if v7 is False else _freeze_value(v7)),
        _b_true if v8 is True else (_b_false if v8 is False else _freeze_value(v8)),
        _b_true if v9 is True else (_b_false if v9 is False else _freeze_value(v9)),
        f10,
        v11 if _type(v11) is _str else _freeze_value(v11),
        v12 if _type(v12) is _str else _freeze_value(v12),
        v13 if _type(v13) is _str else _freeze_value(v13),
        v14 if _type(v14) is _str else _freeze_value(v14),
        f15,
        f16,
    )


def _fingerprint_dict_fast(raw: dict[str, Any]) -> tuple[object, ...]:
    """Unrolled zero-call-overhead fast path for plain ``dict`` containing all 17 keys."""
    _type = type
    _int = int
    _str = str
    _list = list
    _b_true = _BOOL_TRUE
    _b_false = _BOOL_FALSE
    _empty_list = _EMPTY_LIST_FP
    _list_tag = _LIST_TAG

    try:
        v0 = raw["enabled"]
        v1 = raw["buffer_max_size"]
        v2 = raw["max_inject_messages"]
        v3 = raw["initial_inject_messages"]
        v4 = raw["max_chars_per_message"]
        v5 = raw["record_bot_replies"]
        v6 = raw["bot_display_name"]
        v7 = raw["strip_builtin_group_context"]
        v8 = raw["inject_identity_reminder"]
        v9 = raw["inject_identity_in_private"]
        v10 = raw["partner_ids"]
        v11 = raw["partner_label"]
        v12 = raw["partner_hint"]
        v13 = raw["member_hint"]
        v14 = raw["user_profiles_json"]
        v15 = raw["group_whitelist"]
        v16 = raw["group_blacklist"]
    except KeyError:
        return _fingerprint_from_get(raw.get)

    v10_obj: object = v10
    if _type(v10_obj) is _list:
        if not v10:
            f10: object = _empty_list
        elif len(v10) == 1 and _type(v10[0]) is _str:
            f10 = (_list_tag, (v10[0],))
        else:
            f10 = _freeze_str_list(v10)
    else:
        f10 = _freeze_value(v10)

    v15_obj: object = v15
    if _type(v15_obj) is _list:
        if not v15:
            f15: object = _empty_list
        elif len(v15) == 1 and _type(v15[0]) is _str:
            f15 = (_list_tag, (v15[0],))
        else:
            f15 = _freeze_str_list(v15)
    else:
        f15 = _freeze_value(v15)

    v16_obj: object = v16
    if _type(v16_obj) is _list:
        if not v16:
            f16: object = _empty_list
        elif len(v16) == 1 and _type(v16[0]) is _str:
            f16 = (_list_tag, (v16[0],))
        else:
            f16 = _freeze_str_list(v16)
    else:
        f16 = _freeze_value(v16)

    return (
        _b_true if v0 is True else (_b_false if v0 is False else _freeze_value(v0)),
        v1 if _type(v1) is _int else _freeze_value(v1),
        v2 if _type(v2) is _int else _freeze_value(v2),
        v3 if _type(v3) is _int else _freeze_value(v3),
        v4 if _type(v4) is _int else _freeze_value(v4),
        _b_true if v5 is True else (_b_false if v5 is False else _freeze_value(v5)),
        v6 if _type(v6) is _str else _freeze_value(v6),
        _b_true if v7 is True else (_b_false if v7 is False else _freeze_value(v7)),
        _b_true if v8 is True else (_b_false if v8 is False else _freeze_value(v8)),
        _b_true if v9 is True else (_b_false if v9 is False else _freeze_value(v9)),
        f10,
        v11 if _type(v11) is _str else _freeze_value(v11),
        v12 if _type(v12) is _str else _freeze_value(v12),
        v13 if _type(v13) is _str else _freeze_value(v13),
        v14 if _type(v14) is _str else _freeze_value(v14),
        f15,
        f16,
    )


def _list_elems_match(val: list[Any], elems: tuple[Any, ...]) -> bool:
    """Return True iff every element in ``val`` is pointer-identical to ``elems``."""
    idx = 0
    n = len(val)
    while idx < n:
        if val[idx] is not elems[idx]:
            return False
        idx += 1
    return True


def _dict_matches_last_fp(raw: dict[str, Any], last_fp: tuple[Any, ...]) -> bool:
    """Zero-allocation fast-hit check for a 17-key plain ``dict`` against cached fingerprint.

    Soundness: only immutable ``None``, exact ``str``, and exact ``int`` values are stored
    unwrapped in ``last_fp``; booleans use unique sentinels and all containers/mutable
    objects are wrapped in tagged tuples. Pointer identity (``is``) therefore guarantees
    zero false positives, while any miss falls back to exact value-level comparison.
    """
    _b_true = _BOOL_TRUE
    _b_false = _BOOL_FALSE
    _empty_list = _EMPTY_LIST_FP
    _list_tag = _LIST_TAG
    _type = type
    _list = list
    _tuple = tuple

    (
        e0,
        e1,
        e2,
        e3,
        e4,
        e5,
        e6,
        e7,
        e8,
        e9,
        e10,
        e11,
        e12,
        e13,
        e14,
        e15,
        e16,
    ) = last_fp

    try:
        v0 = raw["enabled"]
        if not ((v0 is True and e0 is _b_true) or (v0 is False and e0 is _b_false)):
            return False
        if raw["buffer_max_size"] is not e1:
            return False
        if raw["max_inject_messages"] is not e2:
            return False
        if raw["initial_inject_messages"] is not e3:
            return False
        if raw["max_chars_per_message"] is not e4:
            return False
        v5 = raw["record_bot_replies"]
        if not ((v5 is True and e5 is _b_true) or (v5 is False and e5 is _b_false)):
            return False
        if raw["bot_display_name"] is not e6:
            return False
        v7 = raw["strip_builtin_group_context"]
        if not ((v7 is True and e7 is _b_true) or (v7 is False and e7 is _b_false)):
            return False
        v8 = raw["inject_identity_reminder"]
        if not ((v8 is True and e8 is _b_true) or (v8 is False and e8 is _b_false)):
            return False
        v9 = raw["inject_identity_in_private"]
        if not ((v9 is True and e9 is _b_true) or (v9 is False and e9 is _b_false)):
            return False
        if raw["partner_label"] is not e11:
            return False
        if raw["partner_hint"] is not e12:
            return False
        if raw["member_hint"] is not e13:
            return False
        if raw["user_profiles_json"] is not e14:
            return False
        v10 = raw["partner_ids"]
        v15 = raw["group_whitelist"]
        v16 = raw["group_blacklist"]
    except KeyError:
        return False

    v10_obj: object = v10
    if _type(v10_obj) is not _list:
        return False
    if not v10:
        if e10 is not _empty_list:
            return False
    else:
        e10_obj: object = e10
        if _type(e10_obj) is not _tuple or e10[0] is not _list_tag:
            return False
        elems10 = e10[1]
        n10 = len(v10)
        if n10 != len(elems10):
            return False
        if n10 == 1:
            if v10[0] is not elems10[0]:
                return False
        elif not _list_elems_match(v10, elems10):
            return False

    v15_obj: object = v15
    if _type(v15_obj) is not _list:
        return False
    if not v15:
        if e15 is not _empty_list:
            return False
    else:
        e15_obj: object = e15
        if _type(e15_obj) is not _tuple or e15[0] is not _list_tag:
            return False
        elems15 = e15[1]
        n15 = len(v15)
        if n15 != len(elems15):
            return False
        if n15 == 1:
            if v15[0] is not elems15[0]:
                return False
        elif not _list_elems_match(v15, elems15):
            return False

    v16_obj: object = v16
    if _type(v16_obj) is not _list:
        return False
    if not v16:
        if e16 is not _empty_list:
            return False
    else:
        e16_obj: object = e16
        if _type(e16_obj) is not _tuple or e16[0] is not _list_tag:
            return False
        elems16 = e16[1]
        n16 = len(v16)
        if n16 != len(elems16):
            return False
        if n16 == 1:
            if v16[0] is not elems16[0]:
                return False
        elif not _list_elems_match(v16, elems16):
            return False

    return True


def compute_config_fingerprint(raw: Mapping[str, Any] | None) -> tuple[object, ...]:
    """Compute a lightweight hashable value-level fingerprint across the 17 frozen keys.

    Detects scalar edits, bool-vs-int type changes, in-place ``list`` mutations,
    and nested ``Mapping`` edits without ever raising ``TypeError``.
    """
    if isinstance(raw, dict):
        if not raw:
            return _EMPTY_CONFIG_FINGERPRINT
        raw_type: type[object] = type(raw)
        if raw_type is dict and len(raw) >= 17:
            return _fingerprint_dict_fast(raw)
        return _fingerprint_from_get(raw.get)
    mapping = _as_mapping(raw)
    if mapping is None:
        return _EMPTY_CONFIG_FINGERPRINT
    return _fingerprint_from_get(mapping.get)


class ConfigSnapshotCache:
    """Instance-scoped fingerprint cache for hot-reloading host plugin configuration."""

    __slots__ = ("_last_fingerprint", "_last_settings")

    def __init__(self) -> None:
        self._last_fingerprint: tuple[object, ...] | None = None
        self._last_settings: PluginSettings | None = None

    def get_or_parse(
        self,
        raw: Mapping[str, Any] | None,
    ) -> tuple[PluginSettings, bool]:
        """Return ``(settings, changed)``; O(1) cache hit skips parsing and ``json.loads``."""
        cached = self._last_settings
        last_fp = self._last_fingerprint
        if isinstance(raw, dict):
            if not raw:
                fingerprint = _EMPTY_CONFIG_FINGERPRINT
            else:
                raw_type: type[object] = type(raw)
                if raw_type is dict and len(raw) >= 17:
                    if (
                        cached is not None
                        and last_fp is not None
                        and _dict_matches_last_fp(raw, last_fp)
                    ):
                        return cached, False
                    fingerprint = _fingerprint_dict_fast(raw)
                else:
                    fingerprint = _fingerprint_from_get(raw.get)
        else:
            fingerprint = compute_config_fingerprint(raw)

        if cached is not None:
            try:
                if fingerprint == last_fp:
                    return cached, False
            except Exception:
                pass
        parsed = parse_plugin_settings(raw)
        self._last_fingerprint = fingerprint
        self._last_settings = parsed
        return parsed, True


def is_group_enabled(settings: PluginSettings, platform_id: str, group_id: str) -> bool:
    """Check whether the plugin is enabled for ``(platform_id, group_id)``.

    Short-circuits in O(1) without calling ``make_group_key`` when disabled,
    when ``group_id`` is blank, or when both whitelist and blacklist are empty.
    """
    if not settings.enabled:
        return False
    gid = group_id.strip()
    if not gid:
        return False

    blacklist = settings.group_blacklist_set
    whitelist = settings.group_whitelist_set
    if not blacklist and not whitelist:
        return True

    gkey = make_group_key(platform_id, gid)
    if blacklist and (gid in blacklist or gkey in blacklist):
        return False
    if not whitelist:
        return True
    return gid in whitelist or gkey in whitelist


__all__ = (
    "FROZEN_CONFIG_KEYS",
    "ConfigSnapshotCache",
    "compute_config_fingerprint",
    "is_group_enabled",
    "parse_plugin_settings",
)
