"""Pure offline unit tests for ``core.buffer.GroupRingBuffer``."""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable, Iterator

import pytest

import core.buffer as buffer_module
from core.buffer import GroupRingBuffer
from core.models import GroupRecord, make_group_key
from core.ports import GroupBufferPort

GROUP_A = make_group_key("test_platform", "<GROUP_ID_A>")
GROUP_B = make_group_key("test_platform", "<GROUP_ID_B>")
GROUP_C = make_group_key("test_platform", "<GROUP_ID_C>")
GROUP_A_OTHER_PLATFORM = make_group_key("other_platform", "<GROUP_ID_A>")


def _fixed_clock(value: str = "21:10:00") -> Callable[[], str]:
    return lambda: value


class _CountingDeque(deque[GroupRecord]):
    """Test deque subclass that counts reverse iterations and yielded items."""

    def __init__(self, items: deque[GroupRecord], *, maxlen: int) -> None:
        super().__init__(items, maxlen=maxlen)
        self.reverse_calls: int = 0
        self.yielded_items: int = 0

    def __reversed__(self) -> Iterator[GroupRecord]:
        self.reverse_calls += 1
        for item in super().__reversed__():
            self.yielded_items += 1
            yield item


def test_implements_port_and_uses_slots_and_clamps_capacities() -> None:
    buf = GroupRingBuffer(max_size=0, max_cursors_per_group=-3, max_groups=0)
    port_ref: GroupBufferPort = buf
    assert port_ref is buf
    assert not hasattr(buf, "__dict__")
    assert buf.max_size == 1
    assert buf.max_cursors_per_group == 1
    assert buf.max_groups == 1

    seq1 = buf.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "first", "umo_1", "10:00:01"
    )
    seq2 = buf.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "second", "umo_1", "10:00:02"
    )
    assert (seq1, seq2) == (1, 2)
    records = buf.fetch_delta(GROUP_A, "umo_reader")
    assert [r.seq for r in records] == [2]


def test_empty_or_blank_group_key_is_safe_noop() -> None:
    buf = GroupRingBuffer(clock=_fixed_clock())
    for invalid_key in ("", "   ", "\t\n"):
        assert (
            buf.append_user_message(
                invalid_key,
                "test_member_uid_1",
                "<MEMBER_NICKNAME>",
                "ignored",
                "umo_1",
            )
            == 0
        )
        assert (
            buf.append_bot_reply(
                invalid_key,
                "umo_1",
                "<BOT_DISPLAY_NAME>",
                "<MEMBER_NICKNAME>",
                "ignored reply",
            )
            == 0
        )
        assert buf.fetch_delta(invalid_key, "umo_1", exclude_seq=1) == []
        buf.reset_cursor(invalid_key, "umo_1")


def test_multi_group_and_multi_platform_strict_isolation() -> None:
    buf = GroupRingBuffer(clock=_fixed_clock("12:00:00"))

    seq_a1 = buf.append_user_message(
        GROUP_A, "test_partner_uid_1", "<PARTNER_NICKNAME>(伴侣)", "msg in A1", "umo_a1"
    )
    seq_b1 = buf.append_user_message(
        GROUP_B, "test_member_uid_1", "<MEMBER_NICKNAME>", "msg in B1", "umo_b1"
    )
    seq_other_a1 = buf.append_user_message(
        GROUP_A_OTHER_PLATFORM,
        "test_known_uid_1",
        "<KNOWN_USER_1_NICKNAME>",
        "msg in other platform A",
        "umo_other_a1",
    )
    seq_a2 = buf.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "msg in A2", "umo_a2"
    )

    assert seq_a1 == 1
    assert seq_b1 == 1
    assert seq_other_a1 == 1
    assert seq_a2 == 2

    delta_a = buf.fetch_delta(GROUP_A, "umo_observer_a")
    delta_b = buf.fetch_delta(GROUP_B, "umo_observer_b")
    delta_other = buf.fetch_delta(GROUP_A_OTHER_PLATFORM, "umo_observer_other")

    assert [r.content for r in delta_a] == ["msg in A1", "msg in A2"]
    assert [r.seq for r in delta_a] == [1, 2]
    assert [r.content for r in delta_b] == ["msg in B1"]
    assert [r.content for r in delta_other] == ["msg in other platform A"]


def test_multi_user_cursor_isolation_and_bot_reply_no_self_repeat() -> None:
    buf = GroupRingBuffer(clock=_fixed_clock("20:05:00"))

    # 1. User A speaks -> seq=1
    seq1 = buf.append_user_message(
        GROUP_A,
        "test_partner_uid_1",
        "<PARTNER_NICKNAME>(伴侣)",
        "今晚吃什么",
        "umo_a",
        "20:05:01",
    )
    assert seq1 == 1

    # User A triggers LLM -> excludes seq=1, cursor advances to 1
    assert buf.fetch_delta(GROUP_A, "umo_a", exclude_seq=seq1) == []

    # 2. Bot replies to User A -> seq=2; advances ONLY umo_a cursor to 2
    seq2 = buf.append_bot_reply(
        GROUP_A,
        "umo_a",
        "<BOT_DISPLAY_NAME>",
        "<PARTNER_NICKNAME>(伴侣)",
        "吃火锅吧",
        "20:05:02",
    )
    assert seq2 == 2

    # 3. User B speaks -> seq=3, fetches delta excluding seq=3 -> sees seq=1 and seq=2
    seq3 = buf.append_user_message(
        GROUP_A,
        "test_member_uid_1",
        "<MEMBER_NICKNAME>",
        "我也想吃火锅",
        "umo_b",
        "20:05:03",
    )
    assert seq3 == 3

    delta_b = buf.fetch_delta(GROUP_A, "umo_b", exclude_seq=seq3)
    assert [r.seq for r in delta_b] == [1, 2]
    assert delta_b[0].is_bot is False
    assert delta_b[0].reply_to_tag == ""
    assert delta_b[1].is_bot is True
    assert delta_b[1].sender_id == "__bot__"
    assert delta_b[1].sender_tag == "<BOT_DISPLAY_NAME>"
    assert delta_b[1].reply_to_tag == "<PARTNER_NICKNAME>(伴侣)"
    assert (
        delta_b[1].rendered_line
        == "[20:05:02] <BOT_DISPLAY_NAME>(你) -> <PARTNER_NICKNAME>(伴侣): 吃火锅吧"
    )

    # 4. User A speaks again -> seq=4, fetches delta excluding seq=4 -> sees ONLY seq=3
    seq4 = buf.append_user_message(
        GROUP_A,
        "test_partner_uid_1",
        "<PARTNER_NICKNAME>(伴侣)",
        "那一起去吧",
        "umo_a",
        "20:05:04",
    )
    assert seq4 == 4

    delta_a = buf.fetch_delta(GROUP_A, "umo_a", exclude_seq=seq4)
    assert [r.seq for r in delta_a] == [3]
    assert delta_a[0].content == "我也想吃火锅"

    # 5. Non-destructive check: User C joining later still reads all 4 records
    delta_c = buf.fetch_delta(GROUP_A, "umo_c")
    assert [r.seq for r in delta_c] == [1, 2, 3, 4]


def test_exclude_seq_dedup_and_concurrent_interleaved_message() -> None:
    buf = GroupRingBuffer(clock=_fixed_clock("14:00:00"))

    # Empty buffer with exclude_seq advances cursor even though buffer has no records
    assert buf.fetch_delta(GROUP_A, "umo_pre", exclude_seq=2) == []

    s1 = buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m1", "umo_1")
    s2 = buf.append_user_message(
        GROUP_A, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", "m2", "umo_2"
    )
    # umo_pre already had cursor 2 -> sees nothing for s1, s2
    assert buf.fetch_delta(GROUP_A, "umo_pre") == []

    # Establish umo_1 cursor at s2
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_1")] == [s1, s2]

    # Concurrent case: umo_1 sends s3, then umo_2 sends s4 BEFORE umo_1 fetches
    s3 = buf.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m3 from u1", "umo_1"
    )
    s4 = buf.append_user_message(
        GROUP_A, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", "m4 from u2", "umo_2"
    )
    delta = buf.fetch_delta(GROUP_A, "umo_1", exclude_seq=s3)
    assert [r.seq for r in delta] == [s4]
    # Next turn sees nothing
    assert buf.fetch_delta(GROUP_A, "umo_1") == []


def test_reset_cursor_and_fresh_session_recovery_without_affecting_others() -> None:
    buf = GroupRingBuffer(max_size=40, clock=_fixed_clock("15:00:00"))
    for i in range(1, 11):
        buf.append_user_message(
            GROUP_A,
            "test_member_uid_1",
            "<MEMBER_NICKNAME>",
            f"line {i}",
            "umo_other",
        )

    # Both umo_a and umo_b advance to seq=10
    assert len(buf.fetch_delta(GROUP_A, "umo_a", initial_inject=10)) == 10
    assert len(buf.fetch_delta(GROUP_A, "umo_b", initial_inject=10)) == 10
    assert buf.fetch_delta(GROUP_A, "umo_a") == []
    assert buf.fetch_delta(GROUP_A, "umo_b") == []

    # /reset clears ONLY umo_a cursor
    buf.reset_cursor(GROUP_A, "umo_a")
    s11 = buf.append_user_message(
        GROUP_A, "test_partner_uid_1", "<PARTNER_NICKNAME>(伴侣)", "new msg", "umo_a"
    )
    assert s11 == 11

    backfill_a = buf.fetch_delta(GROUP_A, "umo_a", exclude_seq=s11, initial_inject=4)
    assert [r.seq for r in backfill_a] == [7, 8, 9, 10]
    # Cursor is now at 11 -> next turn gets nothing
    assert buf.fetch_delta(GROUP_A, "umo_a") == []

    # umo_b was NOT reset -> only gets incremental seq=11
    delta_b = buf.fetch_delta(GROUP_A, "umo_b")
    assert [r.seq for r in delta_b] == [11]

    # Second safety net: is_fresh_session=True backfills even when cursor exists
    fresh_b = buf.fetch_delta(
        GROUP_A,
        "umo_b",
        is_fresh_session=True,
        initial_inject=3,
    )
    assert [r.seq for r in fresh_b] == [9, 10, 11]
    assert buf.fetch_delta(GROUP_A, "umo_b") == []

    # Resetting unknown group or unknown umo is safe
    buf.reset_cursor(GROUP_B, "umo_missing")
    buf.reset_cursor(GROUP_A, "umo_missing")


def test_ring_eviction_preserves_monotonic_seq() -> None:
    buf = GroupRingBuffer(max_size=5, clock=_fixed_clock("16:00:00"))
    seqs = [
        buf.append_user_message(
            GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", f"msg {i}", "umo_1"
        )
        for i in range(1, 13)
    ]
    assert seqs == list(range(1, 13))

    # Reader catches up from scratch -> sees newest 5 (seq 8..12)
    records = buf.fetch_delta(GROUP_A, "umo_reader", initial_inject=10)
    assert [r.seq for r in records] == [8, 9, 10, 11, 12]

    # Reader whose cursor was evicted (cursor=2) gets all remaining records above cursor
    buf2 = GroupRingBuffer(max_size=3, clock=_fixed_clock("16:00:00"))
    buf2.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m1", "umo_1")
    buf2.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m2", "umo_1")
    assert [r.seq for r in buf2.fetch_delta(GROUP_A, "umo_slow")] == [1, 2]
    for i in range(3, 8):
        buf2.append_user_message(
            GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", f"m{i}", "umo_1"
        )
    assert [r.seq for r in buf2.fetch_delta(GROUP_A, "umo_slow")] == [5, 6, 7]


def test_o1_empty_delta_fast_exits_and_reverse_max_inject_truncation() -> None:
    buf = GroupRingBuffer(max_size=50, clock=_fixed_clock("17:00:00"))

    # Single-record fast exit where tail_seq == exclude_seq and len(dq) == 1
    buf_single = GroupRingBuffer(max_size=1, clock=_fixed_clock("17:00:00"))
    buf_single.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m1", "umo_a")
    assert [r.seq for r in buf_single.fetch_delta(GROUP_A, "umo_a")] == [1]
    s2 = buf_single.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m2", "umo_a"
    )
    assert s2 == 2
    assert buf_single.fetch_delta(GROUP_A, "umo_a", exclude_seq=s2) == []
    # Cursor advanced to 2 despite empty return
    assert buf_single.fetch_delta(GROUP_A, "umo_a") == []

    # Multi-record fast exit: tail_seq == exclude_seq and dq[-2].seq <= last_seq
    s1 = buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m1", "umo_a")
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_a")] == [s1]
    # tail_seq <= last_seq fast exit
    assert buf.fetch_delta(GROUP_A, "umo_a") == []
    # User A sends follow-up m2; nobody else spoke -> fast exit + cursor advances to 2
    s2 = buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m2", "umo_a")
    assert buf.fetch_delta(GROUP_A, "umo_a", exclude_seq=s2) == []
    assert buf.fetch_delta(GROUP_A, "umo_a") == []

    # Reverse early-stop truncation when unseen count > max_inject
    for i in range(3, 33):
        buf.append_user_message(
            GROUP_A, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", f"m{i}", "umo_b"
        )
    s33 = buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m33", "umo_a")
    assert s33 == 33

    delta = buf.fetch_delta(GROUP_A, "umo_a", exclude_seq=s33, max_inject=5)
    assert [r.seq for r in delta] == [28, 29, 30, 31, 32]
    assert all(isinstance(r, GroupRecord) for r in delta)
    # Cursor advanced to 33 -> immediate fast-exit on next call
    assert buf.fetch_delta(GROUP_A, "umo_a") == []

    # Non-positive inject limits clamp safely to 1
    s34 = buf.append_user_message(
        GROUP_A, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", "m34", "umo_b"
    )
    s35 = buf.append_user_message(
        GROUP_A, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", "m35", "umo_b"
    )
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_a", max_inject=0)] == [s35]
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_brand_new", initial_inject=0)] == [s35]
    assert s34 == 34


def test_o1_fast_exit_zero_scan_and_ok_reverse_early_stop_step_count() -> None:
    buf = GroupRingBuffer(max_size=50, clock=_fixed_clock("17:30:00"))
    for i in range(1, 41):
        buf.append_user_message(
            GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", f"m{i}", "umo_other"
        )

    # Install counting deque for GROUP_A
    spy = _CountingDeque(buf._buffers[GROUP_A], maxlen=buf.max_size)  # pyright: ignore[reportPrivateUsage]
    buf._buffers[GROUP_A] = spy  # pyright: ignore[reportPrivateUsage]

    # Branch A initial backfill (initial_inject=4): stops after 4 items out of 40
    first = buf.fetch_delta(GROUP_A, "umo_a", initial_inject=4)
    assert [r.seq for r in first] == [37, 38, 39, 40]
    assert spy.reverse_calls == 1
    assert spy.yielded_items == 4

    # O(1) fast exit #1: tail_seq (40) <= last_seq (40) -> zero reverse scans
    assert buf.fetch_delta(GROUP_A, "umo_a") == []
    assert spy.reverse_calls == 1
    assert spy.yielded_items == 4

    # O(1) fast exit #2: tail_seq == exclude_seq (41) and dq[-2].seq (40) <= last_seq (40)
    s41 = buf.append_user_message(
        GROUP_A, "test_partner_uid_1", "<PARTNER_NICKNAME>(伴侣)", "self msg", "umo_a"
    )
    assert s41 == 41
    assert buf.fetch_delta(GROUP_A, "umo_a", exclude_seq=s41) == []
    assert spy.reverse_calls == 1
    assert spy.yielded_items == 4

    # Branch B O(k) early-stop: 10 new + 1 excluded tail -> max_inject=4 visits only 5 items
    for i in range(42, 52):
        buf.append_user_message(
            GROUP_A, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", f"m{i}", "umo_other"
        )
    s52 = buf.append_user_message(
        GROUP_A, "test_partner_uid_1", "<PARTNER_NICKNAME>(伴侣)", "self msg 2", "umo_a"
    )
    assert s52 == 52
    spy.reverse_calls = 0
    spy.yielded_items = 0

    delta = buf.fetch_delta(GROUP_A, "umo_a", exclude_seq=s52, max_inject=4)
    assert [r.seq for r in delta] == [48, 49, 50, 51]
    assert spy.reverse_calls == 1
    assert spy.yielded_items == 5


def test_lru_max_cursors_per_group_eviction() -> None:
    buf = GroupRingBuffer(
        max_size=20,
        clock=_fixed_clock("18:00:00"),
        max_cursors_per_group=3,
    )
    for i in range(1, 7):
        buf.append_user_message(
            GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", f"m{i}", "umo_seed"
        )

    # Register 3 cursors: order [umo_1, umo_2, umo_3]
    assert len(buf.fetch_delta(GROUP_A, "umo_1")) == 6
    assert len(buf.fetch_delta(GROUP_A, "umo_2")) == 6
    assert len(buf.fetch_delta(GROUP_A, "umo_3")) == 6

    # Touch umo_1 via empty-delta fetch -> LRU order becomes [umo_2, umo_3, umo_1]
    assert buf.fetch_delta(GROUP_A, "umo_1") == []

    # Register umo_4 -> evicts least-recently-used cursor (umo_2)
    assert len(buf.fetch_delta(GROUP_A, "umo_4")) == 6

    # umo_1, umo_3, umo_4 remain tracked (incremental empty delta)
    assert buf.fetch_delta(GROUP_A, "umo_1") == []
    assert buf.fetch_delta(GROUP_A, "umo_3") == []
    assert buf.fetch_delta(GROUP_A, "umo_4") == []

    # umo_2 was evicted -> triggers fresh backfill (initial_inject=2 -> seq 5, 6)
    backfill = buf.fetch_delta(GROUP_A, "umo_2", initial_inject=2)
    assert [r.seq for r in backfill] == [5, 6]

    # Bot reply cursor update also respects max_cursors_per_group
    # Current order: [umo_3, umo_4, umo_2] (umo_1 was evicted when umo_2 came back)
    buf.append_bot_reply(GROUP_A, "umo_5", "<BOT_DISPLAY_NAME>", "<MEMBER_NICKNAME>", "bot reply")
    # umo_3 should now be evicted -> backfills initial_inject=2 -> [6, 7]
    backfill_u3 = buf.fetch_delta(GROUP_A, "umo_3", initial_inject=2)
    assert [r.seq for r in backfill_u3] == [6, 7]


def test_lru_max_groups_eviction_cleans_seq_and_cursors() -> None:
    buf = GroupRingBuffer(
        max_size=10,
        clock=_fixed_clock("19:00:00"),
        max_groups=2,
    )

    buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "A1", "umo_a")
    buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "A2", "umo_a")
    buf.append_user_message(GROUP_B, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", "B1", "umo_b")
    assert [r.seq for r in buf.fetch_delta(GROUP_B, "umo_b")] == [1]

    # Touch GROUP_A so GROUP_B becomes least recently used
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_a")] == [1, 2]

    # Inserting GROUP_C must evict GROUP_B (and its seq counter + cursors)
    seq_c1 = buf.append_user_message(
        GROUP_C, "test_partner_uid_1", "<PARTNER_NICKNAME>(伴侣)", "C1", "umo_c"
    )
    assert seq_c1 == 1

    # GROUP_A survived with intact cursor and seq counter
    assert buf.fetch_delta(GROUP_A, "umo_a") == []
    seq_a3 = buf.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "A3", "umo_a"
    )
    assert seq_a3 == 3
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_a")] == [3]

    # GROUP_B was completely evicted: empty delta and fresh seq starting from 1
    assert buf.fetch_delta(GROUP_B, "umo_b") == []
    seq_b_new = buf.append_user_message(
        GROUP_B, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", "B new", "umo_b"
    )
    assert seq_b_new == 1
    # GROUP_B's old cursor was purged too, so umo_b sees the fresh seq=1 record
    assert [r.seq for r in buf.fetch_delta(GROUP_B, "umo_b")] == [1]


def test_resize_shrink_expand_and_noop_preserve_seq_and_cursors() -> None:
    buf = GroupRingBuffer(max_size=20, clock=_fixed_clock("21:00:00"))
    for i in range(1, 16):
        buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", f"m{i}", "umo_1")
    # Advance umo_keep cursor to 15 before resizing
    assert len(buf.fetch_delta(GROUP_A, "umo_keep")) == 15

    # No-op resize with identical capacity
    buf.resize(20)
    assert buf.max_size == 20

    # Shrink 20 -> 5 retains newest 5 records (11..15)
    buf.resize(5)
    assert buf.max_size == 5
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_fresh", initial_inject=20)] == [
        11,
        12,
        13,
        14,
        15,
    ]
    # Existing cursor preserved
    assert buf.fetch_delta(GROUP_A, "umo_keep") == []
    # Seq continues monotonically at 16
    s16 = buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "m16", "umo_1")
    assert s16 == 16
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_keep")] == [16]

    # Expand 5 -> 30 retains existing 5 records and can grow up to 30
    buf.resize(30)
    assert buf.max_size == 30
    for i in range(17, 35):
        buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", f"m{i}", "umo_1")
    # Buffer had [12..16] (5 items) + [17..34] (18 items) = 23 items <= 30
    all_after_expand = buf.fetch_delta(GROUP_A, "umo_expand_check", initial_inject=30)
    assert len(all_after_expand) == 23
    assert all_after_expand[0].seq == 12
    assert all_after_expand[-1].seq == 34

    # Defensive clamp on invalid resize <= 0
    buf.resize(0)
    assert buf.max_size == 1
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_clamp_check")] == [34]


def test_clock_determinism_and_one_second_default_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Custom clock is called every time (never cached), and explicit timestamp bypasses it
    ticks = iter(["08:00:01", "08:00:02", "08:00:03"])
    calls = 0

    def custom_clock() -> str:
        nonlocal calls
        calls += 1
        return next(ticks)

    buf_custom = GroupRingBuffer(clock=custom_clock)
    buf_custom.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "a", "umo_1")
    buf_custom.append_user_message(
        GROUP_A,
        "test_member_uid_1",
        "<MEMBER_NICKNAME>",
        "explicit",
        "umo_1",
        timestamp="09:30:45",
    )
    buf_custom.append_bot_reply(GROUP_A, "umo_1", "<BOT_DISPLAY_NAME>", "<MEMBER_NICKNAME>", "b")
    assert calls == 2
    records = buf_custom.fetch_delta(GROUP_A, "umo_observer")
    assert [r.timestamp for r in records] == ["08:00:01", "09:30:45", "08:00:02"]

    # 2. Default clock caches within the same integer second and refreshes next second
    fake_now = [1700000000.15]
    strftime_calls = 0
    real_strftime = time.strftime

    def fake_time() -> float:
        return fake_now[0]

    def spy_strftime(fmt: str, t: time.struct_time) -> str:
        nonlocal strftime_calls
        strftime_calls += 1
        return real_strftime(fmt, t)

    monkeypatch.setattr(buffer_module.time, "time", fake_time)
    monkeypatch.setattr(buffer_module.time, "strftime", spy_strftime)

    buf_default = GroupRingBuffer()
    buf_default.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "same-sec-1", "umo_1"
    )
    fake_now[0] = 1700000000.95
    buf_default.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "same-sec-2", "umo_1"
    )
    assert strftime_calls == 1

    fake_now[0] = 1700000001.05
    buf_default.append_bot_reply(
        GROUP_A, "umo_1", "<BOT_DISPLAY_NAME>", "<MEMBER_NICKNAME>", "next-sec"
    )
    assert strftime_calls == 2

    default_records = buf_default.fetch_delta(GROUP_A, "umo_observer")
    assert len(default_records) == 3
    hhmmss_re = re.compile(r"^\d{2}:\d{2}:\d{2}$")
    for rec in default_records:
        assert hhmmss_re.match(rec.timestamp)
    assert default_records[0].timestamp == default_records[1].timestamp
    assert default_records[2].timestamp != default_records[1].timestamp


def test_peek_recent_empty_unknown_blank_and_non_positive_limit() -> None:
    buf = GroupRingBuffer(clock=_fixed_clock("22:00:00"))

    # Unknown group, blank group_key, and limit <= 0 must return [] without creating buckets
    assert buf.peek_recent(GROUP_A) == []
    assert buf.peek_recent(GROUP_A, limit=0) == []
    assert buf.peek_recent(GROUP_A, limit=-5) == []
    assert buf.peek_recent("", limit=5) == []
    assert buf.peek_recent("   ", limit=5) == []
    assert buf._buffers == {}  # pyright: ignore[reportPrivateUsage]
    assert buf._cursors == {}  # pyright: ignore[reportPrivateUsage]
    assert buf._seq_counters == {}  # pyright: ignore[reportPrivateUsage]

    # Existing group with empty deque bucket (allocated by fetch_delta with exclude_seq)
    assert buf.fetch_delta(GROUP_B, "umo_b", exclude_seq=1) == []
    cursors_before = {g: list(c.items()) for g, c in buf._cursors.items()}  # pyright: ignore[reportPrivateUsage]
    assert buf.peek_recent(GROUP_B, limit=5) == []
    assert {g: list(c.items()) for g, c in buf._cursors.items()} == cursors_before  # pyright: ignore[reportPrivateUsage]


def test_peek_recent_slicing_order_mixed_records_and_isolation() -> None:
    buf = GroupRingBuffer(max_size=20, clock=_fixed_clock("22:10:00"))

    buf.append_user_message(
        GROUP_A, "test_partner_uid_1", "<PARTNER_NICKNAME>(伴侣)", "u1", "umo_a", "22:10:01"
    )
    buf.append_bot_reply(
        GROUP_A, "umo_a", "<BOT_DISPLAY_NAME>", "<PARTNER_NICKNAME>(伴侣)", "b2", "22:10:02"
    )
    buf.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "u3", "umo_b", "22:10:03"
    )
    buf.append_user_message(
        GROUP_B, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", "other group", "umo_other"
    )
    buf.append_user_message(
        GROUP_A_OTHER_PLATFORM,
        "test_member_uid_2",
        "<KNOWN_USER_1_NICKNAME>",
        "other platform",
        "umo_other_plat",
    )
    buf.append_user_message(
        GROUP_A, "test_partner_uid_1", "<PARTNER_NICKNAME>(伴侣)", "u4", "umo_a", "22:10:04"
    )
    buf.append_bot_reply(
        GROUP_A, "umo_b", "<BOT_DISPLAY_NAME>", "<MEMBER_NICKNAME>", "b5", "22:10:05"
    )
    buf.append_user_message(
        GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", "u6", "umo_b", "22:10:06"
    )

    # Non-positive limit on populated group
    assert buf.peek_recent(GROUP_A, limit=0) == []
    assert buf.peek_recent(GROUP_A, limit=-1) == []

    # limit < len (default limit=5 and explicit limit=3)
    top3 = buf.peek_recent(GROUP_A, limit=3)
    assert [r.seq for r in top3] == [4, 5, 6]
    assert [r.content for r in top3] == ["u4", "b5", "u6"]
    assert [r.is_bot for r in top3] == [False, True, False]

    default5 = buf.peek_recent(GROUP_A)
    assert [r.seq for r in default5] == [2, 3, 4, 5, 6]

    # limit == len and limit > len
    exact6 = buf.peek_recent(GROUP_A, limit=6)
    over10 = buf.peek_recent(GROUP_A, limit=10)
    assert [r.seq for r in exact6] == [1, 2, 3, 4, 5, 6]
    assert [r.seq for r in over10] == [1, 2, 3, 4, 5, 6]

    # Multi-group / multi-platform isolation
    assert [r.content for r in buf.peek_recent(GROUP_B, limit=5)] == ["other group"]
    assert [r.content for r in buf.peek_recent(GROUP_A_OTHER_PLATFORM, limit=5)] == [
        "other platform"
    ]

    # Shallow copy isolation: mutating returned list must not affect internal deque
    top3.clear()
    over10.pop()
    assert [r.seq for r in buf.peek_recent(GROUP_A, limit=6)] == [1, 2, 3, 4, 5, 6]


def test_peek_recent_zero_side_effects_on_cursors_lru_and_seq_and_ok_scan() -> None:
    buf = GroupRingBuffer(max_size=50, max_groups=2, clock=_fixed_clock("22:30:00"))

    for i in range(1, 11):
        buf.append_user_message(GROUP_A, "test_member_uid_1", "<MEMBER_NICKNAME>", f"a{i}", "umo_a")
    # Establish a partial cursor for umo_read at seq=4 while umo_unread has no cursor
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_read", initial_inject=4)] == [
        7,
        8,
        9,
        10,
    ]
    # Add 3 more messages in GROUP_A (seqs 11..13)
    for i in range(11, 14):
        buf.append_user_message(
            GROUP_A, "test_partner_uid_1", "<PARTNER_NICKNAME>(伴侣)", f"a{i}", "umo_partner"
        )
    # Add GROUP_B so LRU order in _buffers is strictly [GROUP_A, GROUP_B]
    buf.append_user_message(GROUP_B, "test_member_uid_2", "<KNOWN_USER_1_NICKNAME>", "b1", "umo_b")

    # Install counting deque on GROUP_A to prove O(limit) reverse early-stop
    spy = _CountingDeque(buf._buffers[GROUP_A], maxlen=buf.max_size)  # pyright: ignore[reportPrivateUsage]
    buf._buffers[GROUP_A] = spy  # pyright: ignore[reportPrivateUsage]

    buffer_keys_before = list(buf._buffers.keys())  # pyright: ignore[reportPrivateUsage]
    cursors_before = {g: list(c.items()) for g, c in buf._cursors.items()}  # pyright: ignore[reportPrivateUsage]
    seqs_before = dict(buf._seq_counters)  # pyright: ignore[reportPrivateUsage]

    # Repeated peek_recent calls on existing and non-existent groups
    for _ in range(3):
        peeked = buf.peek_recent(GROUP_A, limit=4)
        assert [r.seq for r in peeked] == [10, 11, 12, 13]
        assert buf.peek_recent(GROUP_C, limit=5) == []

    # O(limit) early stop: 3 calls * 4 items = 12 yielded items out of 3 * 13 = 39
    assert spy.reverse_calls == 3
    assert spy.yielded_items == 12

    # Zero side effects on _buffers keys/LRU order, _cursors, and _seq_counters
    assert list(buf._buffers.keys()) == buffer_keys_before  # pyright: ignore[reportPrivateUsage]
    assert {g: list(c.items()) for g, c in buf._cursors.items()} == cursors_before  # pyright: ignore[reportPrivateUsage]
    assert dict(buf._seq_counters) == seqs_before  # pyright: ignore[reportPrivateUsage]

    # Both partially-read and brand-new users still receive exact unread records on fetch_delta
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_read")] == [11, 12, 13]
    assert [r.seq for r in buf.fetch_delta(GROUP_A, "umo_unread", initial_inject=15)] == list(
        range(1, 14)
    )

    # Prove peek_recent never calls move_to_end on _buffers:
    # Make LRU order [GROUP_A, GROUP_B] by touching GROUP_B, peek GROUP_A, then insert GROUP_C.
    assert [r.seq for r in buf.fetch_delta(GROUP_B, "umo_b")] == [1]
    assert list(buf._buffers.keys()) == [GROUP_A, GROUP_B]  # pyright: ignore[reportPrivateUsage]
    assert len(buf.peek_recent(GROUP_A, limit=3)) == 3
    assert list(buf._buffers.keys()) == [GROUP_A, GROUP_B]  # pyright: ignore[reportPrivateUsage]
    buf.append_user_message(GROUP_C, "test_member_uid_1", "<MEMBER_NICKNAME>", "c1", "umo_c")
    assert list(buf._buffers.keys()) == [GROUP_B, GROUP_C]  # pyright: ignore[reportPrivateUsage]
