"""Pure offline unit tests for ``core/formatter.py`` (Wave 2 T2.3)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import pytest

from core.formatter import MessageFormatter
from core.models import PluginSettings, SenderIdentity

# ---------------------------------------------------------------------------
# Lightweight duck-typed fake message components (zero astrbot imports)
# ---------------------------------------------------------------------------


@dataclass
class Plain:
    text: object = ""


@dataclass
class At:
    qq: object = ""
    name: object = ""


class AtAll:
    pass


@dataclass
class Reply:
    message_str: object = ""
    chain: object = ()
    text: object = ""


class Image:
    pass


class Face:
    pass


class Record:
    pass


class Video:
    pass


class File:
    pass


class Poke:
    """Unknown protocol control component that must be silently ignored."""


class Metadata:
    """Unknown metadata component with arbitrary payload."""

    def __init__(self, payload: dict[str, str]) -> None:
        self.payload = payload


# ---------------------------------------------------------------------------
# Fake IdentityLookupPort stub & spy
# ---------------------------------------------------------------------------


class FakeIdentityLookup:
    """Offline stub implementing ``IdentityLookupPort`` with call counting."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self._partners: frozenset[str] = frozenset({"test_partner_uid_1"})
        self._known: dict[str, tuple[str, str]] = {
            "test_known_uid_1": ("KnownAlias", "群内熟人"),
            "test_known_note_only_1": ("", "仅备注群友"),
        }

    def resolve(self, user_id: str, nickname: str = "") -> SenderIdentity:
        uid = user_id.strip()
        nick = nickname.strip()
        if uid in self._partners:
            return SenderIdentity(user_id=uid, nickname=nick, role="partner")
        if uid in self._known:
            alias, note = self._known[uid]
            return SenderIdentity(user_id=uid, nickname=nick, role="known", alias=alias, note=note)
        return SenderIdentity(user_id=uid, nickname=nick, role="member")

    def lookup_display_tag(self, user_id: str, fallback_name: str = "") -> str:
        self.calls.append((user_id, fallback_name))
        return self.resolve(user_id, fallback_name).display_tag


def _make_settings(
    *,
    max_chars_per_message: int = 160,
    bot_display_name: str = "助手",
) -> PluginSettings:
    return PluginSettings(
        max_chars_per_message=max_chars_per_message,
        bot_display_name=bot_display_name,
    )


# ---------------------------------------------------------------------------
# 1. All 9 component types + mixed chain + unknown component degradation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("component", "expected_token"),
    [
        (AtAll(), "[@全体成员]"),
        (Image(), "[图片]"),
        (Face(), "[表情]"),
        (Record(), "[语音]"),
        (Video(), "[视频]"),
        (File(), "[文件]"),
    ],
)
def test_static_media_and_atall_components(component: object, expected_token: str) -> None:
    formatter = MessageFormatter()
    result = formatter.format_components([component], settings=_make_settings())

    assert result.text == expected_token
    assert result.has_media is True
    assert result.is_command is False
    assert result.is_reset_command is False
    assert result.truncated is False
    assert result.should_record is True


def test_plain_collapses_multiline_and_unicode_whitespace() -> None:
    formatter = MessageFormatter()
    raw = "  第一行\r\n\n\t第二行\u3000\u3000第三行\xa0  第四行  \n"
    result = formatter.format_components([Plain(raw)], settings=_make_settings())

    assert result.text == "第一行 第二行 第三行 第四行"
    assert "\n" not in result.text
    assert "\r" not in result.text
    assert result.has_media is False
    assert result.should_record is True


def test_mixed_all_nine_components_chain() -> None:
    formatter = MessageFormatter()
    lookup = FakeIdentityLookup()
    settings = _make_settings(max_chars_per_message=300, bot_display_name="BotAlias")

    chain: list[object] = [
        Reply(message_str="上一条方案\n请确认"),
        At(qq="test_bot_uid_1", name="OriginalBotCard"),
        Plain("  帮我看下  "),
        At(qq="test_partner_uid_1", name="PartnerNick"),
        Plain("和"),
        At(qq="test_known_uid_1", name="KnownNick"),
        AtAll(),
        Image(),
        Face(),
        Record(),
        Video(),
        File(),
        Poke(),
        Metadata({"k": "v"}),
    ]
    result = formatter.format_components(
        chain,
        settings=settings,
        identity_lookup=lookup,
        bot_self_id="test_bot_uid_1",
    )

    assert result.text == (
        "[引用: 上一条方案 请确认] @BotAlias 帮我看下 @PartnerNick(伴侣) 和 "
        "@KnownNick(KnownAlias) [@全体成员] [图片] [表情] [语音] [视频] [文件]"
    )
    assert result.has_media is True
    assert result.is_command is False
    assert result.truncated is False
    assert result.should_record is True


def test_unknown_components_only_ignored_silently() -> None:
    formatter = MessageFormatter()
    result = formatter.format_components(
        [Poke(), Metadata({"a": "b"}), None],
        settings=_make_settings(),
    )

    assert result.text == ""
    assert result.has_media is False
    assert result.should_record is False


# ---------------------------------------------------------------------------
# 2. @ mention identity enrichment, bot self-recognition, and fallbacks
# ---------------------------------------------------------------------------


def test_at_mention_identities_and_fallbacks() -> None:
    formatter = MessageFormatter()
    lookup = FakeIdentityLookup()
    settings = _make_settings(bot_display_name="小助手")

    # Bot self recognition (even with whitespace around bot_self_id)
    res_bot = formatter.format_components(
        [At(qq="test_bot_uid_1", name="WeirdCard")],
        settings=settings,
        identity_lookup=lookup,
        bot_self_id="  test_bot_uid_1  ",
    )
    assert res_bot.text == "@小助手"
    assert res_bot.has_media is True
    assert lookup.calls == []  # bot self check short-circuits identity lookup

    # Partner mention
    res_partner = formatter.format_components(
        [At(qq="test_partner_uid_1", name="PartnerNick")],
        settings=settings,
        identity_lookup=lookup,
        bot_self_id="test_bot_uid_1",
    )
    assert res_partner.text == "@PartnerNick(伴侣)"

    # Known user with alias
    res_known = formatter.format_components(
        [At(qq="test_known_uid_1", name="KnownNick")],
        settings=settings,
        identity_lookup=lookup,
    )
    assert res_known.text == "@KnownNick(KnownAlias)"

    # Known user with note only (no alias -> base nickname)
    res_note_only = formatter.format_components(
        [At(qq="test_known_note_only_1", name="NoteNick")],
        settings=settings,
        identity_lookup=lookup,
    )
    assert res_note_only.text == "@NoteNick"

    # Regular member with nickname and without nickname (fallback to id[:8])
    res_member = formatter.format_components(
        [
            At(qq="test_member_uid_1", name="MemberNick"),
            At(qq="test_member_uid_long_999", name=""),
        ],
        settings=settings,
        identity_lookup=lookup,
    )
    assert res_member.text == "@MemberNick @test_mem"

    # Without identity_lookup: integer qq, name-only, id-only
    res_no_lookup = formatter.format_components(
        [
            At(qq=1234567890, name=""),
            At(qq="", name="OnlyName"),
            At(qq=98765, name="Card\nName"),
            At(qq="", name=""),
        ],
        settings=settings,
        identity_lookup=None,
    )
    assert res_no_lookup.text == "@12345678 @OnlyName @Card Name"
    assert "\n" not in res_no_lookup.text
    assert res_no_lookup.has_media is True


def test_empty_at_component_is_skipped_without_media_flag() -> None:
    formatter = MessageFormatter()
    result = formatter.format_components([At(qq="", name="")], settings=_make_settings())

    assert result.text == ""
    assert result.has_media is False
    assert result.should_record is False


# ---------------------------------------------------------------------------
# 3. Reply 40-char summary boundaries and extraction priority
# ---------------------------------------------------------------------------


def test_reply_40_char_boundaries() -> None:
    formatter = MessageFormatter()
    settings = _make_settings()

    # Short (< 40 chars): no ellipsis
    r_short = formatter.format_components([Reply(message_str="短引用内容")], settings=settings)
    assert r_short.text == "[引用: 短引用内容]"
    assert r_short.has_media is True

    # Exactly 40 chars: no ellipsis
    exact_40 = "a" * 40
    r_exact = formatter.format_components([Reply(message_str=exact_40)], settings=settings)
    assert r_exact.text == f"[引用: {exact_40}]"

    # 41 chars: truncated to 40 chars + single U+2026 ellipsis
    over_41 = "b" * 41
    r_over = formatter.format_components([Reply(message_str=over_41)], settings=settings)
    assert r_over.text == f"[引用: {'b' * 40}…]"

    # Multiline whitespace collapse inside Reply
    r_multi = formatter.format_components(
        [Reply(message_str="  第一行\n\n第二行\t第三行  ")],
        settings=settings,
    )
    assert r_multi.text == "[引用: 第一行 第二行 第三行]"

    # Empty / unextractable Reply -> "[引用]"
    r_empty = formatter.format_components(
        [Reply(message_str="   ", chain=[Image()], text="\n\t")],
        settings=settings,
    )
    assert r_empty.text == "[引用]"
    assert r_empty.has_media is True
    assert r_empty.should_record is True


def test_reply_extraction_priority_and_chain_budget() -> None:
    formatter = MessageFormatter()
    settings = _make_settings()

    # Priority 1: message_str wins over chain and text
    r1 = formatter.format_components(
        [Reply(message_str="from_msg_str", chain=[Plain("from_chain")], text="from_text")],
        settings=settings,
    )
    assert r1.text == "[引用: from_msg_str]"

    # Priority 2: whitespace message_str falls back to chain Plain segments
    r2 = formatter.format_components(
        [
            Reply(
                message_str="   ",
                chain=[Image(), Plain("第一段\n"), Plain("第二段")],
                text="from_text",
            )
        ],
        settings=settings,
    )
    assert r2.text == "[引用: 第一段 第二段]"

    # Priority 3: empty message_str & media-only chain falls back to text
    r3 = formatter.format_components(
        [Reply(message_str="", chain=[Image()], text="来自备用文本")],
        settings=settings,
    )
    assert r3.text == "[引用: 来自备用文本]"

    # Reply.chain boundary: 39 chars + next Plain -> space at index 39 + ellipsis
    r4 = formatter.format_components(
        [Reply(chain=[Plain("x" * 39), Plain("more")])],
        settings=settings,
    )
    assert r4.text == f"[引用: {'x' * 39} …]"

    # Reply.chain boundary: 40 chars + whitespace-only Plain -> NOT truncated
    r5 = formatter.format_components(
        [Reply(chain=[Plain("y" * 40), Plain("   \n ")])],
        settings=settings,
    )
    assert r5.text == f"[引用: {'y' * 40}]"

    # 100KB Reply.message_str bounded to 40 chars + ellipsis
    r_huge = formatter.format_components(
        [Reply(message_str="z" * 100_000)],
        settings=settings,
    )
    assert r_huge.text == f"[引用: {'z' * 40}…]"


# ---------------------------------------------------------------------------
# 4. Command detection, /reset & /new fast-reject, whitespace vs pure media
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("components", "fallback", "expected_cmd", "expected_reset"),
    [
        ([Plain("/reset")], "", True, True),
        ([Plain("/RESET")], "", True, True),
        ([Plain("/reset 确认")], "", True, True),
        ([Plain("/new")], "", True, True),
        ([Plain("/New\n清空")], "", True, True),
        ([At(qq="test_bot_uid_1", name="Bot"), Plain("  /reset")], "", True, True),
        ([Plain("  \n "), At(qq="test_bot_uid_1"), Plain("\t/NEW arg")], "", True, True),
        ([Plain("/reset_all")], "", True, False),
        ([Plain("/reset_other")], "", True, False),
        ([Plain("/newsletter")], "", True, False),
        ([Plain("/sid")], "", True, False),
        ([Plain("   /help")], "", True, False),
        ([Plain("/")], "", True, False),
        ([Plain("你好世界")], "", False, False),
        ([Plain("普通消息 /reset")], "", False, False),
        ([Plain("hello"), Plain("/reset")], "", False, False),
        ([], "  /RESET  ", True, True),
        ([], "/help me", True, False),
        ([], "普通回退文本", False, False),
        ([], "   \n\t  ", False, False),
        ([Image()], "/reset", False, False),  # non-empty components ignores raw_text_fallback
    ],
)
def test_command_and_reset_detection_matrix(
    components: list[object],
    fallback: str,
    expected_cmd: bool,
    expected_reset: bool,
) -> None:
    formatter = MessageFormatter()
    settings = _make_settings()

    assert formatter.detect_reset_command(components, raw_text_fallback=fallback) is expected_reset

    normalized = formatter.format_components(
        components,
        settings=settings,
        raw_text_fallback=fallback,
    )
    assert normalized.is_command is expected_cmd
    assert normalized.is_reset_command is expected_reset
    if expected_cmd:
        assert normalized.should_record is False


def test_reset_command_with_large_leading_whitespace_across_chunk_boundary() -> None:
    formatter = MessageFormatter()
    settings = _make_settings()

    # Command split right across the 512-byte fast-leading probe boundary
    text_reset = (" " * 510) + "/reset" + (" x" * 500)
    text_not_reset = (" " * 510) + "/reset_all" + (" x" * 500)
    text_plain = (" " * 600) + "normal text"

    assert formatter.detect_reset_command([Plain(text_reset)]) is True
    assert formatter.detect_reset_command([Plain(text_not_reset)]) is False
    assert formatter.detect_reset_command([Plain(text_plain)]) is False

    res_reset = formatter.format_components([Plain(text_reset)], settings=settings)
    assert res_reset.is_command is True
    assert res_reset.is_reset_command is True
    assert res_reset.should_record is False

    res_not_reset = formatter.format_components([Plain(text_not_reset)], settings=settings)
    assert res_not_reset.is_command is True
    assert res_not_reset.is_reset_command is False
    assert res_not_reset.should_record is False


def test_reset_command_after_budget_overflow_stays_consistent() -> None:
    formatter = MessageFormatter()
    settings = _make_settings(max_chars_per_message=20)
    chain: Sequence[object] = [Image() for _ in range(10)] + [Plain("/reset")]

    assert formatter.detect_reset_command(chain) is True
    normalized = formatter.format_components(chain, settings=settings)
    assert normalized.is_command is True
    assert normalized.is_reset_command is True
    assert normalized.has_media is True
    assert normalized.truncated is True
    assert normalized.should_record is False


def test_whitespace_only_filtered_while_pure_media_recorded() -> None:
    formatter = MessageFormatter()
    settings = _make_settings()

    blank = formatter.format_components([Plain("  \n\r\t  "), Plain("")], settings=settings)
    assert blank.text == ""
    assert blank.has_media is False
    assert blank.should_record is False

    empty = formatter.format_components([], settings=settings)
    assert empty.text == ""
    assert empty.has_media is False
    assert empty.should_record is False

    pure_image = formatter.format_components([Image()], settings=settings)
    assert pure_image.text == "[图片]"
    assert pure_image.has_media is True
    assert pure_image.should_record is True

    pure_record = formatter.format_components([Record()], settings=settings)
    assert pure_record.text == "[语音]"
    assert pure_record.has_media is True
    assert pure_record.should_record is True


def test_bot_reply_starting_with_slash_preserves_text() -> None:
    """Hook 3 formats bot replies using ``format_components`` and reads ``.text``."""
    formatter = MessageFormatter()
    result = formatter.format_components(
        [Plain("/etc/hosts\n用于本地解析")],
        settings=_make_settings(),
    )
    assert result.text == "/etc/hosts 用于本地解析"
    assert result.is_command is True
    assert result.should_record is False


# ---------------------------------------------------------------------------
# 5. Bounded whitespace collapse equivalence & 100KB / 200-component early stop
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "budget"),
    [
        ("", 20),
        ("   \n\t  ", 20),
        ("a" * 600 + "b" * 600, 20),
        ("word " * 300, 20),
        (" " * 700 + "hello   world", 20),
        (" " * 700 + "hello   world", 5),
        (" " * 700 + "hello   world", 6),
        (" " * 700 + "hello" + " " * 700, 5),
        (" " * 700 + "hello" + " " * 700, 6),
        ("a" * 255 + "b" * 400, 300),  # split mid-word across 256-char chunk
        ("a" * 255 + " " + "b" * 400, 300),  # space right at chunk end
        ("a" * 256 + " " + "b" * 400, 300),  # space right at chunk start
        ("a" * 255 + "\r\n" + "b" * 400, 300),  # CRLF split across chunk boundary
        ("a" * 256 + " " * 600 + "b", 256),  # exact budget + ws chunks + extra char
        ("a" * 256 + " " * 600, 256),  # exact budget + trailing ws chunks only
        ("a" * 255 + " " * 600 + "b", 256),  # budget - 1 + ws chunks + extra char -> trailing space
        ("a" * 255 + " " * 600, 256),  # budget - 1 + trailing ws chunks only -> NO trailing space
        ("foo\t\nbar\u3000baz  " * 200, 160),
    ],
)
def test_bounded_whitespace_collapse_matches_naive_reference(text: str, budget: int) -> None:
    formatter = MessageFormatter()
    ref_full = " ".join(text.split())
    if len(ref_full) > budget:
        expected_text = f"{ref_full[:budget]}…"
        expected_truncated = True
    else:
        expected_text = ref_full
        expected_truncated = False

    result = formatter.format_components(
        [Plain(text)],
        settings=_make_settings(max_chars_per_message=budget),
    )
    assert result.text == expected_text
    assert result.truncated is expected_truncated


def test_zero_and_negative_remaining_budget_whitespace_vs_text() -> None:
    formatter = MessageFormatter()
    settings = _make_settings(max_chars_per_message=20)

    # Remaining budget == 0 with trailing whitespace only -> NOT truncated
    r_zero_ws = formatter.format_components(
        [Plain("a" * 19), Plain("   \n\t  ")],
        settings=settings,
    )
    assert r_zero_ws.text == "a" * 19
    assert r_zero_ws.truncated is False

    # Remaining budget == 0 with huge non-whitespace text -> truncated with space at index 19
    r_zero_huge = formatter.format_components(
        [Plain("a" * 19), Plain("b" * 10_000)],
        settings=settings,
    )
    assert r_zero_huge.text == ("a" * 19) + " …"
    assert r_zero_huge.truncated is True

    # Remaining budget == -1 with huge non-whitespace text -> truncated at exact 20 chars
    r_neg_huge = formatter.format_components(
        [Plain("a" * 20), Plain("b" * 10_000)],
        settings=settings,
    )
    assert r_neg_huge.text == ("a" * 20) + "…"
    assert r_neg_huge.truncated is True


def test_message_truncation_exact_boundaries() -> None:
    formatter = MessageFormatter()
    settings = _make_settings(max_chars_per_message=20)

    # Exactly 20 chars -> NOT truncated
    r_exact = formatter.format_components([Plain("a" * 20)], settings=settings)
    assert r_exact.text == "a" * 20
    assert r_exact.truncated is False

    # Exactly 20 chars + whitespace-only Plain -> STILL NOT truncated
    r_exact_ws = formatter.format_components(
        [Plain("a" * 20), Plain("  \n\t  ")],
        settings=settings,
    )
    assert r_exact_ws.text == "a" * 20
    assert r_exact_ws.truncated is False

    # Exactly 20 chars + non-empty Plain -> truncated, exact 20 chars + ellipsis
    r_exact_more = formatter.format_components(
        [Plain("a" * 20), Plain("x")],
        settings=settings,
    )
    assert r_exact_more.text == ("a" * 20) + "…"
    assert r_exact_more.truncated is True

    # 19 chars + non-empty Plain -> separator space at index 19 + ellipsis
    r_19_more = formatter.format_components(
        [Plain("a" * 19), Plain("x")],
        settings=settings,
    )
    assert r_19_more.text == ("a" * 19) + " …"
    assert r_19_more.truncated is True

    # 21 chars -> truncated to 20 + ellipsis
    r_21 = formatter.format_components([Plain("a" * 21)], settings=settings)
    assert r_21.text == ("a" * 20) + "…"
    assert r_21.truncated is True

    # Raw text fallback truncation
    r_fallback = formatter.format_components(
        [],
        settings=settings,
        raw_text_fallback="b" * 100_000,
    )
    assert r_fallback.text == ("b" * 20) + "…"
    assert r_fallback.truncated is True
    assert r_fallback.has_media is False


def test_100kb_text_and_200_component_spam_chain_early_stop_preserves_tail_media() -> None:
    formatter = MessageFormatter()
    settings = _make_settings(max_chars_per_message=160)

    # 100KB Plain followed by another Plain and a trailing Image
    chain_100kb: Sequence[object] = [
        Plain("长文本片段 " * 20_000),
        Plain("后续文本"),
        Image(),
    ]
    res_100kb = formatter.format_components(chain_100kb, settings=settings)
    expected_prefix = " ".join(("长文本片段 " * 40).split())[:160]
    assert res_100kb.text == f"{expected_prefix}…"
    assert len(res_100kb.text) == 161
    assert res_100kb.truncated is True
    assert res_100kb.has_media is True
    assert res_100kb.should_record is True

    # 200-component spam chain with a single Image at the very end
    chain_200: Sequence[object] = (
        [Plain("a" * 180)] + [Plain("spam") for _ in range(198)] + [Image()]
    )
    res_200 = formatter.format_components(chain_200, settings=settings)
    assert res_200.text == ("a" * 160) + "…"
    assert res_200.truncated is True
    assert res_200.has_media is True

    # 200-component pure-text chain with NO media anywhere -> has_media remains False
    chain_200_text_only: Sequence[object] = [Plain("a" * 180)] + [Plain("spam") for _ in range(199)]
    res_text_only = formatter.format_components(chain_200_text_only, settings=settings)
    assert res_text_only.text == ("a" * 160) + "…"
    assert res_text_only.truncated is True
    assert res_text_only.has_media is False


def test_early_stop_skips_at_lookup_reply_extraction_and_trailing_plain() -> None:
    formatter = MessageFormatter()
    lookup = FakeIdentityLookup()
    settings = _make_settings(max_chars_per_message=40)

    # Trailing At after budget overflow: must NOT call identity_lookup, still sets has_media=True
    chain_with_at: Sequence[object] = [Plain("a" * 100)] + [
        At(qq="test_partner_uid_1", name="PartnerNick") for _ in range(50)
    ]
    res_at = formatter.format_components(chain_with_at, settings=settings, identity_lookup=lookup)
    assert res_at.text == ("a" * 40) + "…"
    assert res_at.truncated is True
    assert res_at.has_media is True
    assert lookup.calls == []

    # Trailing Reply after budget overflow: must NOT access message_str/chain/text
    PoisonReply = type(
        "Reply",
        (),
        {
            "message_str": property(lambda self: (_ for _ in ()).throw(AssertionError("read!"))),
            "chain": property(lambda self: (_ for _ in ()).throw(AssertionError("read!"))),
            "text": property(lambda self: (_ for _ in ()).throw(AssertionError("read!"))),
        },
    )
    res_reply = formatter.format_components([Plain("a" * 100), PoisonReply()], settings=settings)
    assert res_reply.text == ("a" * 40) + "…"
    assert res_reply.truncated is True
    assert res_reply.has_media is True

    # Trailing Plain when has_media is ALREADY True: must NOT read trailing Plain.text
    PoisonPlain = type(
        "Plain",
        (),
        {"text": property(lambda self: (_ for _ in ()).throw(AssertionError("read!")))},
    )
    res_media_first = formatter.format_components(
        [Image(), Plain("b" * 100), PoisonPlain()],
        settings=settings,
    )
    assert res_media_first.text == ("[图片] " + "b" * 35) + "…"
    assert res_media_first.truncated is True
    assert res_media_first.has_media is True


# ---------------------------------------------------------------------------
# 6. Malformed component fault tolerance
# ---------------------------------------------------------------------------


def test_malformed_components_never_raise() -> None:
    formatter = MessageFormatter()
    settings = _make_settings()

    BarePlain = type("Plain", (), {})
    BareAt = type("At", (), {})
    BareReply = type("Reply", (), {})

    chain: list[object] = [
        None,
        BarePlain(),
        Plain(None),
        Plain(12345),
        BareAt(),
        At(qq=None, name=None),
        At(qq=False, name=True),
        At(qq=0, name=""),
        At(qq="id\nwith\rnewline", name=""),
        BareReply(),
        Reply(message_str=123, chain="not_a_list", text=None),
        Reply(message_str="", chain=[None, BarePlain(), Plain(123)], text=""),
        Plain("有效正文"),
    ]
    assert formatter.detect_reset_command(chain) is False

    result = formatter.format_components(chain, settings=settings)
    assert "\n" not in result.text
    assert "\r" not in result.text
    assert "有效正文" in result.text
    assert result.has_media is True
    assert result.should_record is True
