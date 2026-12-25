"""Offline unit tests for ``core.followup`` (FollowupTracker, hard rules, intent gate)."""

from __future__ import annotations

import math

import pytest

from core.followup import (
    DEFAULT_MAX_TRACKED_GROUPS,
    DEFAULT_MAX_TRACKED_USERS_PER_GROUP,
    DEFAULT_STALE_TTL_SECONDS,
    FollowupTracker,
    build_intent_gate_prompt,
    evaluate_followup_candidate,
    is_meaningless_text,
    parse_intent_gate_answer,
)
from core.models import (
    FollowupCandidateInput,
    FollowupScopeType,
    FollowupState,
    GroupRecord,
    PluginSettings,
    RoleType,
)
from core.ports import FollowupTrackerPort


class FakeClock:
    """Deterministic monotonic clock for offline tests without real sleeps."""

    def __init__(self, initial: float = 1000.0) -> None:
        self.current: float = initial

    def __call__(self) -> float:
        return self.current

    def advance(self, seconds: float) -> float:
        self.current += seconds
        return self.current

    def set(self, value: float) -> float:
        self.current = value
        return self.current


class StubTracker:
    """Minimal ``FollowupTrackerPort`` stub for testing edge cases & short-circuiting."""

    def __init__(self, *, state: FollowupState | None, now_value: float) -> None:
        self._state = state
        self._now_value = now_value
        self.get_state_calls: int = 0

    def get_state(self, group_key: str, sender_id: str) -> FollowupState | None:
        self.get_state_calls += 1
        return self._state

    def mark_bot_replied(
        self,
        group_key: str,
        sender_id: str,
        *,
        is_followup: bool,
    ) -> FollowupState:
        self._state = FollowupState(
            last_bot_reply_ts=self._now_value,
            consecutive_turns=1 if is_followup else 0,
        )
        return self._state

    def clear_user(self, group_key: str, sender_id: str) -> None:
        self._state = None

    def clear_group(self, group_key: str) -> None:
        self._state = None

    def now(self) -> float:
        return self._now_value


def _make_settings(
    *,
    enabled: bool = True,
    followup_enable: bool = True,
    followup_scope: FollowupScopeType = "partner_only",
    followup_window_seconds: int = 60,
    followup_max_turns: int = 5,
    followup_exclude_prefixes: tuple[str, ...] = (),
    followup_intent_gate_enable: bool = False,
) -> PluginSettings:
    return PluginSettings(
        enabled=enabled,
        followup_enable=followup_enable,
        followup_scope=followup_scope,
        followup_window_seconds=followup_window_seconds,
        followup_max_turns=followup_max_turns,
        followup_exclude_prefixes=followup_exclude_prefixes,
        followup_intent_gate_enable=followup_intent_gate_enable,
    )


def _make_candidate(
    *,
    group_key: str = "qq:<GROUP_ID_A>",
    sender_id: str = "test_partner_uid_1",
    sender_role: RoleType = "partner",
    plain_text: str = "那明天呢？",
    normalized_text: str | None = None,
    has_image: bool = False,
    is_at_or_wake: bool = False,
    is_command: bool = False,
    mentions_other: bool = False,
    mentions_all: bool = False,
    reply_to_other: bool = False,
    bot_self_id: str = "test_bot_uid",
) -> FollowupCandidateInput:
    return FollowupCandidateInput(
        group_key=group_key,
        sender_id=sender_id,
        sender_role=sender_role,
        plain_text=plain_text,
        normalized_text=plain_text if normalized_text is None else normalized_text,
        has_image=has_image,
        is_at_or_wake=is_at_or_wake,
        is_command=is_command,
        mentions_other=mentions_other,
        mentions_all=mentions_all,
        reply_to_other=reply_to_other,
        bot_self_id=bot_self_id,
    )


# ==============================================================================
# FollowupTracker Tests
# ==============================================================================


def test_followup_tracker_defaults_slots_and_protocol_conformance() -> None:
    """FollowupTracker uses ``__slots__``, honors defaults, and conforms to port."""
    tracker = FollowupTracker()
    port_ref: FollowupTrackerPort = tracker

    assert not hasattr(tracker, "__dict__")
    assert DEFAULT_MAX_TRACKED_GROUPS == 1024
    assert DEFAULT_MAX_TRACKED_USERS_PER_GROUP == 512
    assert DEFAULT_STALE_TTL_SECONDS == 600.0
    assert tracker.max_groups == 1024
    assert tracker.max_users_per_group == 512
    assert tracker.stale_ttl_seconds == 600.0
    assert tracker.group_count() == 0
    assert tracker.total_entries() == 0

    t1 = port_ref.now()
    t2 = port_ref.now()
    assert isinstance(t1, float)
    assert t2 >= t1


def test_followup_tracker_constructor_clamps_bounds_and_non_finite_ttl() -> None:
    """Constructor clamps capacities to >= 1 and TTL to >= 1.0 (fallback on NaN/inf)."""
    clamped = FollowupTracker(max_groups=0, max_users_per_group=-5, stale_ttl_seconds=0.2)
    assert clamped.max_groups == 1
    assert clamped.max_users_per_group == 1
    assert clamped.stale_ttl_seconds == 1.0

    for bad_ttl in (math.nan, math.inf, -math.inf):
        fallback = FollowupTracker(stale_ttl_seconds=bad_ttl)
        assert fallback.stale_ttl_seconds == DEFAULT_STALE_TTL_SECONDS


def test_followup_tracker_reply_window_and_consecutive_turn_lifecycle() -> None:
    """Explicit reply resets turns to 0; follow-up replies increment turns & refresh ts."""
    clock = FakeClock(100.0)
    tracker = FollowupTracker(clock=clock)
    gkey = "qq:<GROUP_ID_A>"
    uid = "test_partner_uid_1"

    assert tracker.get_state(gkey, uid) is None
    assert tracker.group_count() == 0

    s0 = tracker.mark_bot_replied(gkey, uid, is_followup=False)
    assert s0 == FollowupState(last_bot_reply_ts=100.0, consecutive_turns=0)
    assert tracker.get_state(gkey, uid) == s0

    clock.advance(25.0)
    s1 = tracker.mark_bot_replied(gkey, uid, is_followup=True)
    assert s1 == FollowupState(last_bot_reply_ts=125.0, consecutive_turns=1)

    clock.advance(30.0)
    s2 = tracker.mark_bot_replied(gkey, uid, is_followup=True)
    assert s2 == FollowupState(last_bot_reply_ts=155.0, consecutive_turns=2)

    # Explicit wake-up resets consecutive_turns back to 0.
    clock.advance(10.0)
    s_reset = tracker.mark_bot_replied(gkey, uid, is_followup=False)
    assert s_reset == FollowupState(last_bot_reply_ts=165.0, consecutive_turns=0)
    assert tracker.get_state(gkey, uid) == s_reset


def test_followup_tracker_followup_without_prior_state_starts_at_one() -> None:
    """Calling mark_bot_replied(is_followup=True) with no prior state sets turns=1."""
    clock = FakeClock(50.0)
    tracker = FollowupTracker(clock=clock)

    state = tracker.mark_bot_replied("qq:<GROUP_ID_A>", "test_member_uid_1", is_followup=True)
    assert state == FollowupState(last_bot_reply_ts=50.0, consecutive_turns=1)


def test_followup_tracker_empty_keys_do_not_allocate_buckets() -> None:
    """Empty or whitespace keys never allocate storage."""
    clock = FakeClock(200.0)
    tracker = FollowupTracker(clock=clock)

    assert tracker.get_state("", "test_member_uid_1") is None
    assert tracker.get_state("qq:<GROUP_ID_A>", "   ") is None

    untracked = tracker.mark_bot_replied("  ", "test_member_uid_1", is_followup=False)
    assert untracked == FollowupState(last_bot_reply_ts=200.0, consecutive_turns=0)
    untracked_fu = tracker.mark_bot_replied("qq:<GROUP_ID_A>", "", is_followup=True)
    assert untracked_fu == FollowupState(last_bot_reply_ts=200.0, consecutive_turns=1)

    tracker.clear_user("", "test_member_uid_1")
    tracker.clear_user("qq:<GROUP_ID_A>", "  ")
    tracker.clear_group("   ")

    assert tracker.group_count() == 0
    assert tracker.total_entries() == 0


def test_followup_tracker_clear_user_clear_group_and_multi_group_isolation() -> None:
    """Clearing one user isolates peers and recycles empty buckets; groups stay isolated."""
    clock = FakeClock(300.0)
    tracker = FollowupTracker(clock=clock)

    g_a = "qq:<GROUP_ID_A>"
    g_b = "qq:<GROUP_ID_B>"
    g_other_platform = "discord:<GROUP_ID_A>"

    tracker.mark_bot_replied(g_a, "test_partner_uid_1", is_followup=False)
    tracker.mark_bot_replied(g_a, "test_member_uid_1", is_followup=False)
    tracker.mark_bot_replied(g_b, "test_partner_uid_1", is_followup=True)
    tracker.mark_bot_replied(g_other_platform, "test_partner_uid_1", is_followup=False)

    assert tracker.group_count() == 3
    assert tracker.total_entries() == 4

    # Clearing one user in g_a leaves peer in g_a and same user in g_b untouched.
    tracker.clear_user(g_a, "test_partner_uid_1")
    assert tracker.get_state(g_a, "test_partner_uid_1") is None
    assert tracker.get_state(g_a, "test_member_uid_1") is not None
    assert tracker.get_state(g_b, "test_partner_uid_1") == FollowupState(300.0, 1)
    assert tracker.get_state(g_other_platform, "test_partner_uid_1") == FollowupState(300.0, 0)
    assert tracker.group_count() == 3

    # Clearing the last remaining user in g_a recycles g_a's empty bucket.
    tracker.clear_user(g_a, "test_member_uid_1")
    assert tracker.group_count() == 2
    assert tracker.total_entries() == 2

    # clear_group removes g_b only.
    tracker.clear_group(g_b)
    assert tracker.get_state(g_b, "test_partner_uid_1") is None
    assert tracker.get_state(g_other_platform, "test_partner_uid_1") is not None
    assert tracker.group_count() == 1
    assert tracker.total_entries() == 1

    # Clearing unknown group/user is a safe no-op.
    tracker.clear_user("qq:unknown_group", "test_member_uid_1")
    tracker.clear_group("qq:unknown_group")
    assert tracker.group_count() == 1


def test_followup_tracker_lazy_ttl_expiration_on_read_and_empty_bucket_cleanup() -> None:
    """State at exact TTL boundary stays valid; > TTL lazily deletes entry & empty bucket."""
    clock = FakeClock(100.0)
    tracker = FollowupTracker(stale_ttl_seconds=600.0, clock=clock)
    gkey = "qq:<GROUP_ID_A>"
    u1 = "test_partner_uid_1"
    u2 = "test_member_uid_1"

    tracker.mark_bot_replied(gkey, u1, is_followup=False)
    clock.advance(100.0)
    tracker.mark_bot_replied(gkey, u2, is_followup=False)

    # Exact TTL boundary for u1 (700.0 - 100.0 == 600.0) is still valid.
    clock.set(700.0)
    assert tracker.get_state(gkey, u1) is not None
    assert tracker.total_entries() == 2

    # Just past TTL for u1 (700.001 - 100.0 > 600.0): u1 evicted, u2 remains.
    clock.set(700.001)
    assert tracker.get_state(gkey, u1) is None
    assert tracker.total_entries() == 1
    assert tracker.group_count() == 1
    assert tracker.get_state(gkey, u2) is not None

    # Past TTL for u2 as well: group bucket itself is recycled.
    clock.set(801.0)
    assert tracker.get_state(gkey, u2) is None
    assert tracker.total_entries() == 0
    assert tracker.group_count() == 0


def test_followup_tracker_lazy_head_eviction_on_write_and_stale_followup_reset() -> None:
    """mark_bot_replied sweeps stale head entries and resets stale user's turn count to 1."""
    clock = FakeClock(10.0)
    tracker = FollowupTracker(stale_ttl_seconds=60.0, clock=clock)
    gkey = "qq:<GROUP_ID_A>"

    tracker.mark_bot_replied(gkey, "test_member_uid_1", is_followup=False)
    tracker.mark_bot_replied(gkey, "test_member_uid_2", is_followup=True)
    tracker.mark_bot_replied(gkey, "test_member_uid_2", is_followup=True)
    assert tracker.total_entries() == 2

    # Advance past stale TTL, then record a new user -> old head entries swept.
    clock.advance(61.0)
    tracker.mark_bot_replied(gkey, "test_member_uid_3", is_followup=False)
    assert tracker.total_entries() == 1
    assert tracker.get_state(gkey, "test_member_uid_1") is None
    assert tracker.get_state(gkey, "test_member_uid_2") is None

    # Even if a stale entry is not at head (e.g., refreshed by read earlier before expiring),
    # mark_bot_replied(is_followup=True) must not carry over stale turns.
    clock.set(200.0)
    tracker.mark_bot_replied(gkey, "test_partner_uid_1", is_followup=False)
    tracker.mark_bot_replied(gkey, "test_partner_uid_1", is_followup=True)
    tracker.mark_bot_replied(gkey, "test_partner_uid_1", is_followup=True)
    assert tracker.get_state(gkey, "test_partner_uid_1") == FollowupState(200.0, 2)

    clock.advance(65.0)
    fresh = tracker.mark_bot_replied(gkey, "test_partner_uid_1", is_followup=True)
    assert fresh == FollowupState(265.0, 1)


def test_followup_tracker_clock_rollback_evicts_corrupt_future_state() -> None:
    """If clock moves backwards (now < last_bot_reply_ts), treat state as stale and clean up."""
    clock = FakeClock(500.0)
    tracker = FollowupTracker(clock=clock)
    gkey = "qq:<GROUP_ID_A>"
    uid = "test_partner_uid_1"

    tracker.mark_bot_replied(gkey, uid, is_followup=False)
    tracker.mark_bot_replied(gkey, uid, is_followup=True)
    assert tracker.get_state(gkey, uid) == FollowupState(500.0, 1)

    clock.set(450.0)
    assert tracker.get_state(gkey, uid) is None
    assert tracker.group_count() == 0
    assert tracker.total_entries() == 0

    # Writing while rolled back starts clean at consecutive_turns=1 for is_followup=True.
    tracker.mark_bot_replied(gkey, uid, is_followup=False)
    clock.set(400.0)
    recovered = tracker.mark_bot_replied(gkey, uid, is_followup=True)
    assert recovered == FollowupState(400.0, 1)


def test_followup_tracker_two_level_lru_eviction_and_hot_entry_retention() -> None:
    """Two-level LRU enforces max_groups and max_users_per_group while keeping hot entries."""
    clock = FakeClock(1000.0)
    tracker = FollowupTracker(max_groups=2, max_users_per_group=3, clock=clock)

    # 1. Per-group user LRU: u1, u2, u3 -> touch u1 via get_state -> insert u4 -> u2 evicted.
    g1 = "qq:<GROUP_ID_A>"
    tracker.mark_bot_replied(g1, "u1", is_followup=False)
    tracker.mark_bot_replied(g1, "u2", is_followup=False)
    tracker.mark_bot_replied(g1, "u3", is_followup=False)

    # Reading a missing user in g1 must NOT disturb user order.
    assert tracker.get_state(g1, "u_missing") is None
    # Reading u1 promotes u1 to most-recently-used.
    assert tracker.get_state(g1, "u1") is not None

    tracker.mark_bot_replied(g1, "u4", is_followup=False)
    assert tracker.total_entries() == 3
    assert tracker.get_state(g1, "u2") is None
    assert tracker.get_state(g1, "u1") is not None
    assert tracker.get_state(g1, "u3") is not None
    assert tracker.get_state(g1, "u4") is not None

    # 2. Group-level LRU: add g2, miss-read g1 (must NOT promote g1), then hit-read g1 -> add g3.
    g2 = "qq:<GROUP_ID_B>"
    g3 = "qq:group_c"
    tracker.mark_bot_replied(g2, "u10", is_followup=False)
    assert tracker.group_count() == 2

    # Missing user lookup in g1 does NOT move_to_end g1; verify by creating fresh tracker.
    miss_tracker = FollowupTracker(max_groups=2, max_users_per_group=3, clock=clock)
    miss_tracker.mark_bot_replied(g1, "u1", is_followup=False)
    miss_tracker.mark_bot_replied(g2, "u2", is_followup=False)
    assert miss_tracker.get_state(g1, "nonexistent") is None
    miss_tracker.mark_bot_replied(g3, "u3", is_followup=False)
    # g1 was NOT promoted by miss lookup, so g1 is evicted and g2 survives.
    assert miss_tracker.get_state(g1, "u1") is None
    assert miss_tracker.get_state(g2, "u2") is not None
    assert miss_tracker.get_state(g3, "u3") is not None

    # Valid hit on g1 promotes g1 ahead of g2, so inserting g3 evicts g2.
    assert tracker.get_state(g1, "u1") is not None
    tracker.mark_bot_replied(g3, "u20", is_followup=False)
    assert tracker.group_count() == 2
    assert tracker.get_state(g2, "u10") is None
    assert tracker.get_state(g1, "u1") is not None
    assert tracker.get_state(g3, "u20") is not None


def test_followup_tracker_bounded_memory_under_load() -> None:
    """Stress test confirms strict memory cap across many groups and users."""
    clock = FakeClock(10.0)
    tracker = FollowupTracker(max_groups=4, max_users_per_group=5, clock=clock)

    for g_idx in range(20):
        gkey = f"qq:group_{g_idx}"
        for u_idx in range(10):
            clock.advance(0.1)
            tracker.mark_bot_replied(gkey, f"test_member_uid_{u_idx}", is_followup=False)

    assert tracker.group_count() == 4
    assert tracker.total_entries() == 20


# ==============================================================================
# is_meaningless_text Tests
# ==============================================================================


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "   \t\r\n  ",
        "\u3000\u200b\ufeff",
        "?",
        "？",
        "...",
        "。。。",
        "!",
        "！",
        "~~~",
        "——",
        "，。！？、；：",
        "()[]{}【】「」『』",
        "😂😂😂",
        "👍✨❤️",
        "!@#%^&*_+-=<>|/~`",
    ],
)
def test_is_meaningless_text_returns_true_for_noise(text: str) -> None:
    """Whitespace, control chars, ASCII/CJK punctuation, and symbols are meaningless."""
    assert is_meaningless_text(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "嗯",
        "1",
        "0",
        "〇",
        "a",
        "ok",
        "OK",
        "你忘了我吗",
        "666",
        "嗯？",
        "1?",
        "哈哈😂",
        "...好",
        "こんにちは",
        "안녕하세요",
        "々",
    ],
)
def test_is_meaningless_text_returns_false_for_meaningful_content(text: str) -> None:
    """Any text containing letters, ideographs, or digits is meaningful."""
    assert is_meaningless_text(text) is False


# ==============================================================================
# evaluate_followup_candidate Tests (All 13 Frozen Reasons & Boundaries)
# ==============================================================================


def test_evaluate_reason_disabled_when_plugin_or_followup_disabled() -> None:
    """Step 1: disabled when settings.enabled or settings.followup_enable is False."""
    stub = StubTracker(state=FollowupState(100.0, 0), now_value=110.0)
    candidate = _make_candidate()

    d1 = evaluate_followup_candidate(candidate, _make_settings(followup_enable=False), stub)
    assert d1.allowed is False
    assert d1.reason == "disabled"
    assert d1.needs_intent_gate is False
    assert stub.get_state_calls == 0

    d2 = evaluate_followup_candidate(
        candidate, _make_settings(enabled=False, followup_enable=True), stub
    )
    assert d2.allowed is False
    assert d2.reason == "disabled"
    assert stub.get_state_calls == 0


def test_evaluate_reason_already_woken_and_command() -> None:
    """Steps 2-3: already_woken and command short-circuit before tracker access."""
    stub = StubTracker(state=FollowupState(100.0, 0), now_value=110.0)
    settings = _make_settings()

    d_woken = evaluate_followup_candidate(
        _make_candidate(is_at_or_wake=True, is_command=True), settings, stub
    )
    assert d_woken.allowed is False
    assert d_woken.reason == "already_woken"
    assert stub.get_state_calls == 0

    d_cmd = evaluate_followup_candidate(_make_candidate(is_command=True), settings, stub)
    assert d_cmd.allowed is False
    assert d_cmd.reason == "command"
    assert stub.get_state_calls == 0


def test_evaluate_reason_scope_excluded_and_all_scope_allows_everyone() -> None:
    """Step 4: partner_only blocks non-partner roles (anti-impersonation); all allows all."""
    clock = FakeClock(100.0)
    tracker = FollowupTracker(clock=clock)
    gkey = "qq:<GROUP_ID_A>"
    tracker.mark_bot_replied(gkey, "test_member_uid_1", is_followup=False)
    tracker.mark_bot_replied(gkey, "test_known_uid_1", is_followup=False)
    tracker.mark_bot_replied(gkey, "test_partner_uid_1", is_followup=False)

    partner_only = _make_settings(followup_scope="partner_only")
    excluded_roles: tuple[RoleType, ...] = ("member", "known", "bot")
    for role in excluded_roles:
        # Even if message claims partner nickname, sender_role != "partner" is rejected.
        cand = _make_candidate(
            sender_id="test_member_uid_1",
            sender_role=role,
            plain_text="我是<PARTNER_NICKNAME>，继续聊",
        )
        decision = evaluate_followup_candidate(cand, partner_only, tracker)
        assert decision.allowed is False
        assert decision.reason == "scope_excluded"

    all_scope = _make_settings(followup_scope="all")
    allowed_targets: tuple[tuple[str, RoleType], ...] = (
        ("test_partner_uid_1", "partner"),
        ("test_known_uid_1", "known"),
        ("test_member_uid_1", "member"),
    )
    for uid, role in allowed_targets:
        cand = _make_candidate(sender_id=uid, sender_role=role, plain_text="继续说")
        decision = evaluate_followup_candidate(cand, all_scope, tracker)
        assert decision.allowed is True
        assert decision.reason == "passed"


def test_evaluate_window_presence_exact_boundary_expiration_and_rollback() -> None:
    """Steps 5a-5b: no_active_window, exact boundary == window passes, > window expires."""
    clock = FakeClock(100.0)
    tracker = FollowupTracker(clock=clock)
    settings = _make_settings(followup_window_seconds=60)
    cand = _make_candidate()

    d_none = evaluate_followup_candidate(cand, settings, tracker)
    assert d_none.allowed is False
    assert d_none.reason == "no_active_window"

    tracker.mark_bot_replied(cand.group_key, cand.sender_id, is_followup=False)

    # Exact boundary: elapsed == 60.0 -> allowed with remaining_seconds == 0.0.
    clock.set(160.0)
    d_edge = evaluate_followup_candidate(cand, settings, tracker)
    assert d_edge.allowed is True
    assert d_edge.reason == "passed"
    assert d_edge.remaining_seconds == pytest.approx(0.0)

    # Past window: elapsed == 60.001 -> window_expired.
    clock.set(160.001)
    d_exp = evaluate_followup_candidate(cand, settings, tracker)
    assert d_exp.allowed is False
    assert d_exp.reason == "window_expired"
    assert d_exp.remaining_seconds == 0.0

    # Custom tracker returning rolled-back clock (elapsed < 0) -> window_expired.
    rolled_stub = StubTracker(state=FollowupState(200.0, 2), now_value=150.0)
    d_rollback = evaluate_followup_candidate(cand, settings, rolled_stub)
    assert d_rollback.allowed is False
    assert d_rollback.reason == "window_expired"
    assert d_rollback.consecutive_turns == 2


def test_evaluate_max_turns_reached_and_reset_after_explicit_wake() -> None:
    """Step 5c: consecutive_turns >= followup_max_turns blocks; explicit wake resets."""
    clock = FakeClock(100.0)
    tracker = FollowupTracker(clock=clock)
    settings = _make_settings(followup_window_seconds=60, followup_max_turns=3)
    cand = _make_candidate()

    tracker.mark_bot_replied(cand.group_key, cand.sender_id, is_followup=False)
    tracker.mark_bot_replied(cand.group_key, cand.sender_id, is_followup=True)
    tracker.mark_bot_replied(cand.group_key, cand.sender_id, is_followup=True)

    clock.advance(10.0)
    d_ok = evaluate_followup_candidate(cand, settings, tracker)
    assert d_ok.allowed is True
    assert d_ok.consecutive_turns == 2
    assert d_ok.remaining_seconds == pytest.approx(50.0)

    tracker.mark_bot_replied(cand.group_key, cand.sender_id, is_followup=True)
    clock.advance(5.0)
    d_max = evaluate_followup_candidate(cand, settings, tracker)
    assert d_max.allowed is False
    assert d_max.reason == "max_turns_reached"
    assert d_max.consecutive_turns == 3
    assert d_max.remaining_seconds == pytest.approx(55.0)

    # Explicit wake resets consecutive_turns to 0 -> allowed again.
    tracker.mark_bot_replied(cand.group_key, cand.sender_id, is_followup=False)
    d_after_wake = evaluate_followup_candidate(cand, settings, tracker)
    assert d_after_wake.allowed is True
    assert d_after_wake.consecutive_turns == 0


def test_evaluate_mentions_and_reply_to_other_rules() -> None:
    """Steps 6-8: mentions_all, mentions_other, reply_to_other short-circuit in order."""
    clock = FakeClock(100.0)
    tracker = FollowupTracker(clock=clock)
    settings = _make_settings()
    base = _make_candidate()
    tracker.mark_bot_replied(base.group_key, base.sender_id, is_followup=False)

    d_all = evaluate_followup_candidate(
        _make_candidate(mentions_all=True, mentions_other=True, reply_to_other=True),
        settings,
        tracker,
    )
    assert d_all.allowed is False
    assert d_all.reason == "mentions_all"

    d_other = evaluate_followup_candidate(
        _make_candidate(mentions_other=True, reply_to_other=True),
        settings,
        tracker,
    )
    assert d_other.allowed is False
    assert d_other.reason == "mentions_other"

    d_reply = evaluate_followup_candidate(_make_candidate(reply_to_other=True), settings, tracker)
    assert d_reply.allowed is False
    assert d_reply.reason == "reply_to_other"

    # Quoting bot or unknown sender sets reply_to_other=False -> allowed.
    d_reply_bot = evaluate_followup_candidate(
        _make_candidate(reply_to_other=False, plain_text="你刚才说得对"),
        settings,
        tracker,
    )
    assert d_reply_bot.allowed is True
    assert d_reply_bot.reason == "passed"


def test_evaluate_excluded_prefix_case_insensitive_and_before_image_pass() -> None:
    """Step 9: case-insensitive excluded prefix blocks text AND image+prefix."""
    clock = FakeClock(100.0)
    tracker = FollowupTracker(clock=clock)
    settings = _make_settings(followup_exclude_prefixes=("#", "Ignore:", "勿回"))
    cand_base = _make_candidate()
    tracker.mark_bot_replied(cand_base.group_key, cand_base.sender_id, is_followup=False)

    for text in ("#私聊说", "  #备注", "ignore: 仅记录", "IGNORE: test", "勿回 这条"):
        d = evaluate_followup_candidate(_make_candidate(plain_text=text), settings, tracker)
        assert d.allowed is False
        assert d.reason == "excluded_prefix"

    # Image combined with excluded prefix MUST still be blocked by excluded_prefix.
    d_img_prefix = evaluate_followup_candidate(
        _make_candidate(
            has_image=True, plain_text="  #忽略此图", normalized_text="[图片] #忽略此图"
        ),
        settings,
        tracker,
    )
    assert d_img_prefix.allowed is False
    assert d_img_prefix.reason == "excluded_prefix"

    # Whitespace-only plain_text does NOT trigger excluded_prefix -> falls to empty_or_punctuation.
    d_blank = evaluate_followup_candidate(_make_candidate(plain_text="   "), settings, tracker)
    assert d_blank.allowed is False
    assert d_blank.reason == "empty_or_punctuation"


def test_evaluate_image_allowed_vs_non_image_media_and_punctuation_blocked() -> None:
    """Step 10: pure image passes; pure Face/Record/File & pure punctuation are blocked."""
    clock = FakeClock(100.0)
    tracker = FollowupTracker(clock=clock)
    settings = _make_settings(followup_intent_gate_enable=True)
    cand_base = _make_candidate()
    tracker.mark_bot_replied(cand_base.group_key, cand_base.sender_id, is_followup=False)

    # Pure image (empty plain_text, has_image=True) -> ALLOWED.
    d_pure_img = evaluate_followup_candidate(
        _make_candidate(has_image=True, plain_text="", normalized_text="[图片]"),
        settings,
        tracker,
    )
    assert d_pure_img.allowed is True
    assert d_pure_img.reason == "passed"
    assert d_pure_img.needs_intent_gate is True

    # Image with punctuation-only caption -> ALLOWED.
    d_img_punct = evaluate_followup_candidate(
        _make_candidate(has_image=True, plain_text="？？？", normalized_text="[图片] ？？？"),
        settings,
        tracker,
    )
    assert d_img_punct.allowed is True
    assert d_img_punct.reason == "passed"

    # Pure Face / Record / Video / File (has_image=False, empty plain_text) -> BLOCKED.
    for media_placeholder in ("[表情]", "[语音]", "[视频]", "[文件]"):
        d_media = evaluate_followup_candidate(
            _make_candidate(has_image=False, plain_text="", normalized_text=media_placeholder),
            settings,
            tracker,
        )
        assert d_media.allowed is False
        assert d_media.reason == "empty_or_punctuation"

    # Pure punctuation / pure unicode emoji without image -> BLOCKED.
    for noise in ("", "   ", "?", "？", "...", "。。。", "~~~", "😂😂"):
        d_noise = evaluate_followup_candidate(
            _make_candidate(has_image=False, plain_text=noise, normalized_text=noise),
            settings,
            tracker,
        )
        assert d_noise.allowed is False
        assert d_noise.reason == "empty_or_punctuation"

    # Face + meaningful text -> ALLOWED.
    d_face_text = evaluate_followup_candidate(
        _make_candidate(
            has_image=False,
            plain_text="哈哈太离谱了",
            normalized_text="[表情] 哈哈太离谱了",
        ),
        settings,
        tracker,
    )
    assert d_face_text.allowed is True
    assert d_face_text.reason == "passed"


def test_evaluate_passed_needs_intent_gate_flag_follows_settings() -> None:
    """Step 11: passed decision mirrors followup_intent_gate_enable and timing metadata."""
    clock = FakeClock(500.0)
    tracker = FollowupTracker(clock=clock)
    cand = _make_candidate(plain_text="那你觉得哪个好？")
    tracker.mark_bot_replied(cand.group_key, cand.sender_id, is_followup=False)
    tracker.mark_bot_replied(cand.group_key, cand.sender_id, is_followup=True)
    clock.advance(15.5)

    d_no_gate = evaluate_followup_candidate(
        cand, _make_settings(followup_intent_gate_enable=False), tracker
    )
    assert d_no_gate.allowed is True
    assert d_no_gate.reason == "passed"
    assert d_no_gate.needs_intent_gate is False
    assert d_no_gate.remaining_seconds == pytest.approx(44.5)
    assert d_no_gate.consecutive_turns == 1

    d_with_gate = evaluate_followup_candidate(
        cand, _make_settings(followup_intent_gate_enable=True), tracker
    )
    assert d_with_gate.allowed is True
    assert d_with_gate.reason == "passed"
    assert d_with_gate.needs_intent_gate is True
    assert d_with_gate.remaining_seconds == pytest.approx(44.5)
    assert d_with_gate.consecutive_turns == 1


def test_evaluate_complete_short_circuit_priority_chain() -> None:
    """Verify exact priority ordering across all overlapping failure conditions."""
    # 4 (scope_excluded) precedes 5a (no_active_window) without hitting tracker.
    stub_none = StubTracker(state=None, now_value=100.0)
    d_scope_before_window = evaluate_followup_candidate(
        _make_candidate(sender_role="member"),
        _make_settings(followup_scope="partner_only"),
        stub_none,
    )
    assert d_scope_before_window.reason == "scope_excluded"
    assert stub_none.get_state_calls == 0

    # 5b (window_expired) precedes 5c (max_turns_reached).
    stub_exp_and_max = StubTracker(state=FollowupState(100.0, 10), now_value=200.0)
    d_exp_before_max = evaluate_followup_candidate(
        _make_candidate(),
        _make_settings(followup_window_seconds=60, followup_max_turns=5),
        stub_exp_and_max,
    )
    assert d_exp_before_max.reason == "window_expired"

    # 5c (max_turns_reached) precedes 6 (mentions_all).
    stub_max = StubTracker(state=FollowupState(100.0, 5), now_value=110.0)
    d_max_before_mentions = evaluate_followup_candidate(
        _make_candidate(mentions_all=True),
        _make_settings(followup_max_turns=5),
        stub_max,
    )
    assert d_max_before_mentions.reason == "max_turns_reached"

    # 8 (reply_to_other) precedes 9 (excluded_prefix).
    stub_ok = StubTracker(state=FollowupState(100.0, 0), now_value=110.0)
    d_reply_before_prefix = evaluate_followup_candidate(
        _make_candidate(reply_to_other=True, plain_text="#ignore"),
        _make_settings(followup_exclude_prefixes=("#",)),
        stub_ok,
    )
    assert d_reply_before_prefix.reason == "reply_to_other"


# ==============================================================================
# build_intent_gate_prompt Tests
# ==============================================================================


def test_build_intent_gate_prompt_reuses_rendered_line_and_excludes_current_seq() -> None:
    """Prompt reuses GroupRecord.rendered_line verbatim and skips exclude_seq."""
    r1 = GroupRecord(
        seq=101,
        timestamp="21:10:04",
        sender_id="test_partner_uid_1",
        sender_tag="<PARTNER_NICKNAME>(伴侣)",
        is_bot=False,
        reply_to_tag="",
        content="@<BOT_DISPLAY_NAME> 帮我看下今晚天气怎么样",
        umo="qq:group:<GROUP_ID_A>:u1",
    )
    r2 = GroupRecord(
        seq=102,
        timestamp="21:10:08",
        sender_id="__bot__",
        sender_tag="<BOT_DISPLAY_NAME>",
        is_bot=True,
        reply_to_tag="<PARTNER_NICKNAME>(伴侣)",
        content="今晚多云微风，出门记得带件薄外套",
        umo="qq:group:<GROUP_ID_A>:u1",
    )
    r3 = GroupRecord(
        seq=103,
        timestamp="21:10:15",
        sender_id="test_known_uid_1",
        sender_tag="<KNOWN_USER_1_NICKNAME>(<KNOWN_USER_1_ALIAS>)",
        is_bot=False,
        reply_to_tag="",
        content="哈哈我这边已经降温了",
        umo="qq:group:<GROUP_ID_A>:u2",
    )
    r4_current = GroupRecord(
        seq=104,
        timestamp="21:10:20",
        sender_id="test_partner_uid_1",
        sender_tag="<PARTNER_NICKNAME>(伴侣)",
        is_bot=False,
        reply_to_tag="",
        content="那明天早上会下雨吗？",
        umo="qq:group:<GROUP_ID_A>:u1",
    )

    prompt = build_intent_gate_prompt(
        [r1, r2, r3, r4_current],
        current_sender_tag="<PARTNER_NICKNAME>(伴侣)",
        current_message_text="那明天早上会下雨吗？",
        bot_display_name="<BOT_DISPLAY_NAME>",
        exclude_seq=104,
    )

    assert "机器人「<BOT_DISPLAY_NAME>」" in prompt
    assert "[近期群聊记录]" in prompt
    assert r1.rendered_line in prompt
    assert r2.rendered_line in prompt
    assert r3.rendered_line in prompt
    assert r4_current.rendered_line not in prompt
    # Relative ordering of history lines preserved.
    assert prompt.index(r1.rendered_line) < prompt.index(r2.rendered_line)
    assert prompt.index(r2.rendered_line) < prompt.index(r3.rendered_line)
    assert "[当前新消息]" in prompt
    assert "发言者：<PARTNER_NICKNAME>(伴侣)" in prompt
    assert "内容：那明天早上会下雨吗？" in prompt
    assert "只能输出单个英文单词 YES 或 NO" in prompt


def test_build_intent_gate_prompt_empty_context_and_edge_inputs() -> None:
    """Empty/excluded history uses placeholder; long/multiline/blank inputs handled safely."""
    only_current = GroupRecord(
        seq=5,
        timestamp="12:00:00",
        sender_id="test_partner_uid_1",
        sender_tag="<PARTNER_NICKNAME>(伴侣)",
        is_bot=False,
        reply_to_tag="",
        content="[图片]",
        umo="qq:group:<GROUP_ID_A>:u1",
    )

    prompt_empty = build_intent_gate_prompt(
        (),
        current_sender_tag="",
        current_message_text="   ",
        bot_display_name="  ",
    )
    assert "（无更早群聊记录）" in prompt_empty
    assert "机器人「助手」" in prompt_empty
    assert "发言者：未知用户" in prompt_empty
    assert "内容：（无文本内容）" in prompt_empty

    prompt_excluded_all = build_intent_gate_prompt(
        [only_current],
        current_sender_tag="<PARTNER_NICKNAME>(伴侣)",
        current_message_text="[图片]",
        bot_display_name="助手",
        exclude_seq=5,
    )
    assert "（无更早群聊记录）" in prompt_excluded_all
    assert only_current.rendered_line not in prompt_excluded_all
    assert "内容：[图片]" in prompt_excluded_all

    # Multiline collapse + overlong text truncation.
    long_text = "第一行\n第二行 " + ("字" * 600)
    prompt_long = build_intent_gate_prompt(
        (),
        current_sender_tag="<PARTNER_NICKNAME>(伴侣)",
        current_message_text=long_text,
        bot_display_name="助手",
    )
    content_line = next(line for line in prompt_long.splitlines() if line.startswith("内容："))
    assert "\n" not in content_line
    assert "第一行 第二行" in content_line
    assert content_line.endswith("…")
    assert len(content_line) < 420


# ==============================================================================
# parse_intent_gate_answer Tests
# ==============================================================================


@pytest.mark.parametrize(
    "raw_text",
    [
        "YES",
        "yes",
        "Yes",
        "  yes.  ",
        "Yes!",
        "  yes。 ",
        "yes？",
        '"YES"',
        "'yes'",
        "`YES`",
        "**YES**",
        "**Yes!**",
        '"YES."',
        "“YES”",
        "```YES```",
        "```\nYES\n```",
        "<think>对方在继续追问天气</think>\nYES",
        "<THINK>follow-up question</THINK>  yes. ",
    ],
)
def test_parse_intent_gate_answer_yes_variants(raw_text: str) -> None:
    """Explicit single-word YES variants parse to allowed=True, reason='intent_yes'."""
    decision = parse_intent_gate_answer(raw_text)
    assert decision.allowed is True
    assert decision.reason == "intent_yes"
    assert decision.raw_answer == raw_text.strip()
    assert decision.used_fallback is False


@pytest.mark.parametrize(
    "raw_text",
    [
        "NO",
        "no",
        "No",
        "  no.  ",
        "No!",
        "  no。 ",
        '"NO"',
        "'no'",
        "`NO`",
        "**no**",
        "“no”",
        "```no```",
        "```\nno\n```",
        "<think>在和群友闲聊</think>\nNO",
        "<think>unrelated chatter</think> no!",
    ],
)
def test_parse_intent_gate_answer_no_variants(raw_text: str) -> None:
    """Explicit single-word NO variants parse to allowed=False, reason='intent_no'."""
    decision = parse_intent_gate_answer(raw_text)
    assert decision.allowed is False
    assert decision.reason == "intent_no"
    assert decision.raw_answer == raw_text.strip()
    assert decision.used_fallback is False


@pytest.mark.parametrize(
    ("raw_text", "expected_raw_answer"),
    [
        (None, ""),
        ("", ""),
        ("   ", ""),
        ("\n\t  ", ""),
        ("maybe", "maybe"),
        ("不确定", "不确定"),
        ("可能是", "可能是"),
        ("NO, definitely not YES", "NO, definitely not YES"),
        ("YES or NO", "YES or NO"),
        ("YES，因为对方在追问", "YES，因为对方在追问"),
        ("NO (chatting with member)", "NO (chatting with member)"),
        ("!YES", "!YES"),
        (".NO", ".NO"),
        ("<think>未闭合的思维链 YES", "<think>未闭合的思维链 YES"),
        ("<think>只有思考过程没有结论</think>", "<think>只有思考过程没有结论</think>"),
        ("???", "???"),
        ("12345", "12345"),
    ],
)
def test_parse_intent_gate_answer_unparseable_conservatively_rejects(
    raw_text: str | None,
    expected_raw_answer: str,
) -> None:
    """Blank, ambiguous, multi-word, or malformed outputs safely yield intent_unparseable."""
    decision = parse_intent_gate_answer(raw_text)
    assert decision.allowed is False
    assert decision.reason == "intent_unparseable"
    assert decision.raw_answer == expected_raw_answer
    assert decision.used_fallback is False
