"""未公開環境の定義の読み取りの判断（#5037）。通信を含まない純粋な関数を、状態と文の組み合わせで確かめる。"""

from __future__ import annotations

import functools
import json

import git_sandbox
import pytest

from ndf import contracts
from ndf.domains.records import environments_decide as ed

PRINCIPLES = (contracts.contracts_dir() / "data/ndf-common-principles.md").read_text(encoding="utf-8")


def raw(*envs: dict, **extra: object) -> bytes:
    return json.dumps({"version": 1, "unreleased": list(envs), **extra}).encode()


def env(
    name: str = "開発環境",
    *,
    stage: str = "development",
    targets: tuple[str, ...] = ("compose.dev.yml の DB",),
    private: tuple[str, ...] = (),
    **more: object,
) -> dict:
    return {"name": name, "stage": stage, "targets": list(targets), "private": list(private), **more}


ENDED = {"on": "2027-01-10", "reason": "published"}


def test_definition_of_defined_keeps_the_file_order_and_numbers() -> None:
    d = ed.definition_of(raw(env("開発環境"), env("公開前の本番", stage="prelaunch")), base="main", commit="abc")
    assert (d.state, d.base, d.commit, d.problems, d.cause) == (ed.DEFINED, "main", "abc", (), None)
    assert [e.name for e in d.environments] == ["開発環境", "公開前の本番"]


def test_definition_of_an_empty_list_is_defined_with_no_active_environment() -> None:
    d = ed.definition_of(raw())
    assert d.state == ed.DEFINED and ed.active_names(d) == frozenset()


def test_definition_of_none_is_absent_and_never_invents_a_default() -> None:
    d = ed.definition_of(None)
    assert (d.state, d.environments, d.cause) == (ed.ABSENT, (), None)


@pytest.mark.parametrize(
    "bad",
    [
        b"{not json",
        json.dumps({"version": 1}).encode(),
        json.dumps({"version": 1, "unreleased": [{"name": "a", "stage": "development", "targets": ["x"]}]}).encode(),
        json.dumps({"version": 1, "unreleased": [{**env(), "extra": 1}]}).encode(),
        json.dumps({"version": 1, "unreleased": [env(targets=())]}).encode(),
        raw(env("同じ"), env("同じ", stage="prelaunch")),
    ],
    ids=["broken-json", "missing-unreleased", "missing-private", "unknown-field", "empty-targets", "duplicate-name"],
)
def test_definition_of_that_does_not_fit_is_unreadable_with_reasons(bad: bytes) -> None:
    d = ed.definition_of(bad)
    assert d.state == ed.UNREADABLE and d.environments == () and d.problems
    assert d.cause is ed.UnreadableCause.definition_invalid


def test_problems_of_is_empty_for_a_valid_definition() -> None:
    assert ed.problems_of(raw(env(private=()))) == []


@pytest.mark.parametrize(
    "text",
    [
        '{"version": 1, "unreleased": [], "unreleased": []}',
        '{"version": 1, "unreleased": [{"name": "a", "stage": "development", "targets": ["x"], "private": [],'
        ' "ended": {"on": "2027-01-10", "reason": "published"}, "ended": {"on": "2027-01-10", "reason": "published"}}]}',
    ],
    ids=["top-level", "inside-an-environment"],
)
def test_definition_of_with_a_duplicated_key_at_any_level_is_unreadable(text: str) -> None:
    d = ed.definition_of(text.encode())
    assert d.state == ed.UNREADABLE and d.environments == ()


def test_problems_of_does_not_repeat_the_values_it_read() -> None:
    secret = "db.internal.example.test"
    wrong_type = json.dumps({"version": 1, "unreleased": [{**env(secret), "private": secret}]}).encode()
    duplicated = raw(env(secret), env(secret, stage="prelaunch"))
    for bad in (wrong_type, duplicated):
        found = ed.problems_of(bad)
        assert found and not any(secret in p for p in found), found


def test_active_names_exclude_ended_and_basis_follows_the_definition() -> None:
    d = ed.definition_of(raw(env("a"), env("b", stage="prelaunch", targets=("x", "y"), ended=ENDED)), commit="c1")
    assert ed.active_names(d) == frozenset({"a"})
    basis = ed.basis_of(d)
    assert basis.commit == "c1"
    assert [(e.name, e.targets, e.active) for e in basis.environments] == [("a", 1, True), ("b", 2, False)]


def test_active_names_and_basis_are_empty_for_absent_and_unreadable() -> None:
    for d in (ed.definition_of(None), ed.definition_of(b"{")):
        assert ed.active_names(d) == frozenset() and ed.basis_of(d).environments == ()


def test_all_ended_means_no_active_environment() -> None:
    assert ed.active_names(ed.definition_of(raw(env("a", ended=ENDED)))) == frozenset()


def test_scope_section_cuts_up_to_the_next_heading_of_the_same_level() -> None:
    s = ed.scope_section(PRINCIPLES)
    assert s.startswith("### C1〜C4 の当たる範囲") and "## 改訂" not in s


def test_scope_section_does_not_cut_at_a_lower_heading() -> None:
    text = "# t\n\n### C1〜C4 の当たる範囲\n本文\n#### 下の見出し\n続き\n\n### 次\nほか\n"
    assert ed.scope_section(text) == "### C1〜C4 の当たる範囲\n本文\n#### 下の見出し\n続き"


def test_scope_section_without_the_heading_raises() -> None:
    with pytest.raises(ValueError):
        ed.scope_section("# t\n\n### 別の見出し\n")


def test_block_lists_active_environments_with_numbers_and_only_the_ended_record() -> None:
    d = ed.definition_of(raw(env("開発環境", targets=("DB", "API")), env("旧本番", stage="prelaunch", ended=ENDED)), base="main")
    text = ed.block(PRINCIPLES, d)
    assert "環境 0: 開発環境（development）" in text and "対象 0: DB" in text and "対象 1: API" in text
    assert "未公開環境でなくなった" in text and "2027-01-10" in text and "published" in text
    assert "旧本番" not in text
    assert ed.scope_section(PRINCIPLES) in text


def test_block_does_not_change_with_only_the_commit() -> None:
    a = ed.block(PRINCIPLES, ed.definition_of(raw(env()), base="main", commit="c1"))
    b = ed.block(PRINCIPLES, ed.definition_of(raw(env()), base="main", commit="c2"))
    assert a == b and "c1" not in a


@pytest.mark.parametrize("d", [ed.definition_of(None), ed.definition_of(b"{")], ids=["absent", "unreadable"])
def test_block_says_everything_applies_without_a_usable_definition(d: ed.Definition) -> None:
    text = ed.block(PRINCIPLES, d)
    assert "C1〜C4 はすべて当たる" in text and "環境 0" not in text and "対象 0" not in text
    assert ed.SCOPE_HEADING not in text


@pytest.mark.parametrize("newline", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_scope_withheld_replaces_the_scope_section_and_drops_the_references_to_it(newline: str) -> None:
    text = ed.scope_withheld(PRINCIPLES.replace("\n", newline), "定義を渡していない")
    assert f"### {ed.SCOPE_HEADING}\n\n定義を渡していない。{ed.ALL_APPLY}" in text
    assert "未公開環境の中だけに残る" not in text
    assert text.count("当たる範囲") == 1 and "C5〜C8 は環境を区別しない" not in text
    assert "## 改訂" in text and "| C7 |" in text


def test_scope_withheld_without_the_heading_raises() -> None:
    with pytest.raises(ValueError):
        ed.scope_withheld("# t\n\n### 別の見出し\n", "理由")


def test_block_shows_the_form_of_a_judgement_from_the_model_constants() -> None:
    text = ed.block(PRINCIPLES, ed.definition_of(raw(env())))
    for word in ("item", "environment", "target", "operation", "matched_by", "restore", "secret_use", "config_file", "rerun"):
        assert word in text


def test_private_values_cover_ended_environments_longest_first_without_overlap() -> None:
    d = ed.definition_of(raw(env("a", private=("dev.example.test", "dev")), env("b", ended=ENDED, private=("dev.example.test", "0000"))))
    assert ed.private_values(d) == ("dev.example.test", "0000", "dev")


def test_mask_values_tell_no_values_from_an_unknown_range() -> None:
    assert ed.mask_values(ed.definition_of(raw(env(private=("dev.example.test",))))) == ("dev.example.test",)
    assert ed.mask_values(ed.definition_of(None)) == ()
    assert ed.mask_values(ed.Definition(ed.UNREADABLE, (), cause=ed.UnreadableCause.query_failed)) is None


@pytest.mark.parametrize(
    ("text", "values"),
    [
        (raw(env(stage="typo", private=("dev.example.test",))), ("dev.example.test",)),
        (raw(env(stage="typo")), ()),
        (b'{"version": 1, "unreleased": [{"name": "a", "private": ["one"], "private": ["three"]}]}', ("three", "one")),
        (b"{broken", None),
        (b'{"version": 1}', None),
        (raw({"name": "a", "private": "dev.example.test"}), None),
        (raw(env(privates=["dev.example.test"])), None),
        (raw(env(), unrelased=[]), None),
    ],
    ids=["extracted", "no-values", "duplicated-key", "not-json", "no-list", "not-an-array", "unknown-field", "unknown-root-field"],
)
def test_an_invalid_definition_gives_its_private_values_only_when_none_can_be_missed(text: bytes, values: tuple | None) -> None:
    d = ed.definition_of(text)
    assert d.cause == ed.UnreadableCause.definition_invalid and ed.mask_values(d) == values


def test_mask_private_replaces_inside_a_longer_host_but_keeps_other_text() -> None:
    out = ed.mask_private(["api.dev.example.test に接続した", "関係ない文"], ["dev.example.test"])
    assert out == [f"api.{ed.MASKED} に接続した", "関係ない文"]


def test_mask_private_matches_only_at_a_boundary() -> None:
    assert ed.mask_private(["devDependencies と dev と dev-tools"], ["dev"]) == [f"devDependencies と {ed.MASKED} と dev-tools"]


def test_mask_private_ignores_the_letter_case_of_a_host() -> None:
    assert ed.mask_private(["API.Dev.Example.TEST に接続した"], ["dev.example.test"]) == [f"API.{ed.MASKED} に接続した"]


def test_mask_private_hides_a_markdown_escaped_quote_as_well_as_a_plain_one() -> None:
    # `\_x` の `\` は、コードの中なら区切りとして表示されるので、後ろの区切りとみなす（多く伏せる側）
    out = ed.mask_private(["`sample_role` と sample\\_role と sample\\_role\\_x"], ["sample_role"])
    assert out == [f"`{ed.MASKED}` と {ed.MASKED} と {ed.MASKED}\\_x"]


def test_mask_private_treats_a_backslash_before_a_letter_as_a_separator() -> None:
    out = ed.mask_private(["DOMAIN\\sample_role と sample_role\\folder"], ["sample_role"])
    assert out == [f"DOMAIN\\{ed.MASKED} と {ed.MASKED}\\folder"]


@pytest.mark.parametrize("quoted", ["sample&#95;role", "sample&#x5F;role", "sample&lowbar;role"], ids=["decimal", "hex", "named"])
def test_mask_private_hides_a_character_reference_that_shows_the_same_value(quoted: str) -> None:
    assert ed.mask_private([f"{quoted} と {quoted}x"], ["sample_role"]) == [f"{ed.MASKED} と {quoted}x"]


def test_mask_private_ignores_the_letter_case_of_a_character_reference_too() -> None:
    out = ed.mask_private(["&#68;&#69;&#86;.example.test と &#x44;EV.EXAMPLE.TEST"], ["dev.example.test"])
    assert out == [f"{ed.MASKED} と {ed.MASKED}"]


def test_mask_private_hides_every_spelling_inside_code_too() -> None:
    # コードの中は表示では値にならない書き方でも伏せる（多く伏せる側に倒す）
    out = ed.mask_private(["C:\\_secret と `C:\\_secret` と `sample&#95;role`"], ["_secret", "sample_role"])
    assert out == [f"C:{ed.MASKED} と `C:{ed.MASKED}` と `{ed.MASKED}`"]


def test_mask_private_hides_a_value_with_a_backslash_in_a_code_block() -> None:
    assert ed.mask_private(["~~~\nDOMAIN\\_staging\n~~~"], ["DOMAIN\\_staging"]) == [f"~~~\n{ed.MASKED}\n~~~"]


def test_mask_private_does_not_depend_on_backticks_in_other_paragraphs_or_cells() -> None:
    out = ed.mask_private(["段落の末尾 `\n\nsample&#95;role と `code`", "| `a | sample&#95;role | b` |"], ["sample_role"])
    assert out == [f"段落の末尾 `\n\n{ed.MASKED} と `code`", f"| `a | {ed.MASKED} | b` |"]


def test_mask_private_hides_link_destinations_alt_text_and_reference_definitions() -> None:
    text = "[x](https://dev&#46;example.test/a) ![sample&#95;role](i.png)\n\n[r]: https://dev%2Eexample.test"
    out = ed.mask_private([text], ["dev.example.test", "sample_role"])
    assert out == [f"[x](https://{ed.MASKED}/a) ![{ed.MASKED}](i.png)\n\n[r]: https://{ed.MASKED}"]


def test_mask_private_hides_html_bodies_and_attributes() -> None:
    text = '<p>DOMAIN\\_staging</p><a href="https://dev&period;example&#x2e;test">x</a>'
    out = ed.mask_private([text], ["DOMAIN\\_staging", "dev.example.test"])
    assert out == [f'<p>{ed.MASKED}</p><a href="https://{ed.MASKED}">x</a>']


def test_mask_private_hides_a_value_split_by_emphasis_or_tags_and_keeps_the_marks() -> None:
    out = ed.mask_private(["**dev**.example.test と dev<b>.example</b>.test と sample_*role*"], ["dev.example.test", "sample_role"])
    assert out == [f"**{ed.MASKED}** と <b>{ed.MASKED}</b> と *{ed.MASKED}*"]


def test_mask_private_masks_attributes_of_the_tags_it_keeps() -> None:
    out = ed.mask_private(['dev<a href="https://dev.example.test">.example</a>.test'], ["dev.example.test"])
    assert out == [f'<a href="https://{ed.MASKED}">{ed.MASKED}</a>']


def test_mask_private_hides_a_value_split_by_an_html_comment() -> None:
    out = ed.mask_private(["dev<!-- x -->.example.test と dev<!-- a -- b -->.example.test"], ["dev.example.test"])
    assert out == [f"{ed.MASKED}<!-- x --> と {ed.MASKED}<!-- a -- b -->"]


def test_mask_private_keeps_emphasis_after_a_unicode_punctuation() -> None:
    assert ed.mask_private(["dev。**example**.test"], ["dev。example.test"]) == [f"**{ed.MASKED}**"]


@pytest.mark.parametrize("mark", ["*", "~", "`"])
def test_mask_private_returns_quickly_after_a_long_run_of_marks(mark: str) -> None:
    # 値の途中で長い記号の並びの後に合わない文字が来ても、並びの分け方を試し直さない（回数の確認で、時間は測らない）
    text = ("dev" + mark * 5000 + "x ") * 3
    assert ed.mask_private([text], ["dev.example.test"]) == [text]


def test_mask_private_hides_a_value_that_contains_a_tilde() -> None:
    out = ed.mask_private(["https://dev.example.test/~team/a"], ["dev.example.test/~team"])
    assert out == [f"https://{ed.MASKED}/a"]


def test_mask_private_reads_empty_comments_and_quoted_brackets_like_markdown_it() -> None:
    text = 'dev<!---->.example.test と dev<!-->.example.test と dev<b title="a>b">.example</b>.test'
    out = ed.mask_private([text], ["dev.example.test"])
    assert out == [f'{ed.MASKED}<!----> と {ed.MASKED}<!--> と <b title="a>b">{ed.MASKED}</b>']


def test_mask_private_masks_attribute_values_and_drops_an_attribute_named_like_a_value() -> None:
    # 名前が値に当たる属性（`title`）は属性ごと除き、ほかの属性は名前を残して値だけを伏せる
    out = ed.mask_private(['dev<mark title="title" class="title">.example</mark>.test'], ["dev.example.test", "title"])
    assert out == [f'<mark class="{ed.MASKED}">{ed.MASKED}</mark>']


def test_mask_private_keeps_inline_code_around_the_mask() -> None:
    # 動かした閉じのバッククォートが後ろの `x` の開きとつながらないよう、空白で隔てる
    out = ed.mask_private(["item`part`42 と item`part`42`x`"], ["itempart42"])
    assert out == [f"`{ed.MASKED}` と `{ed.MASKED}` `x`"]


def test_mask_private_hides_a_value_with_brackets_that_cannot_close() -> None:
    out = ed.mask_private(["接続先 qa<blue と `qa<blue` と a<!--x"], ["qa<blue", "a<!--x"])
    assert out == [f"接続先 {ed.MASKED} と `{ed.MASKED}` と {ed.MASKED}"]


def test_mask_private_hides_a_value_that_starts_with_a_bracket_or_a_bang() -> None:
    # 値の先頭の `<`・`!` も、`_closable` が替えた文字ごと一致の始まりにする
    out = ed.mask_private(["`<qa-env` と !qa-env と <!--qa"], ["<qa-env", "!qa-env", "<!--qa"])
    assert out == [f"`{ed.MASKED}` と {ed.MASKED} と {ed.MASKED}"]


def test_mask_private_hides_a_value_split_by_underscore_emphasis_or_a_link() -> None:
    text = "qa-_int_.example と [qa-in](https://x.test)ternal.example と dev[.example](https://dev.example.test).test"
    out = ed.mask_private([text], ["qa-int.example", "qa-internal.example", "dev.example.test"])
    assert out == [f"_{ed.MASKED}_ と [{ed.MASKED}](https://x.test) と [{ed.MASKED}](https://{ed.MASKED})"]


def test_mask_private_hides_a_reference_that_shows_several_characters() -> None:
    assert ed.mask_private(["&fjlig;ord と &FJLIG;ord と f&#106;ord"], ["fjord"]) == [f"{ed.MASKED} と {ed.MASKED} と {ed.MASKED}"]


@pytest.mark.parametrize("value", ["~team", "*team", "`team", "_team", "[team", "!team", "~~team"])
def test_mask_private_reads_a_run_of_the_marks_a_value_starts_with_once(value: str) -> None:
    # 値の先頭と同じ記号の並びを、開始位置ごとに読み直さない（回数の確認で、時間は測らない）
    text = value[0] * 20000 + " x"
    assert ed.mask_private([text], [value]) == [text]
    assert ed.mask_private([value[0] * 3 + value[1:]], [value]) == [value[0] * 2 + ed.MASKED]


def test_mask_private_drops_an_attribute_of_a_kept_tag_whose_name_is_a_value() -> None:
    out = ed.mask_private(['dev<b dev.example.test title="dev.example.test" id=x>.example</b>.test'], ["dev.example.test"])
    assert out == [f'<b title="{ed.MASKED}" id=x>{ed.MASKED}</b>']


@pytest.mark.parametrize("tail", ["team", "x"], ids=["masked", "not_masked"])
def test_mask_private_reads_a_run_of_the_same_mark_as_the_value_once(tail: str) -> None:
    # 値の `~` と同じ記号が長く続いても、並びを開始位置ごとに読み直さない（回数の確認で、時間は測らない）
    text = ("dev.example.test/" + "~" * 20000 + tail + " ") * 3
    expected = (f"{'~' * 19999}{ed.MASKED} " * 3) if tail == "team" else text
    assert ed.mask_private([text], ["dev.example.test/~team"]) == [expected]


@pytest.mark.parametrize("opener", ["dev<!-- ", 'dev<b title="'], ids=["comment", "tag"])
def test_mask_private_skips_openers_that_cannot_close(opener: str) -> None:
    # 閉じられない開きを値を探す前に除く（回数の確認で、時間は測らない）
    text = opener * 3000
    assert ed.mask_private([text], ["dev.example.test"]) == [text]


def test_mask_private_does_not_join_a_value_across_a_line_break_tag() -> None:
    text = "dev<br>.example.test と dev<p>.example.test"
    assert ed.mask_private([text], ["dev.example.test"]) == [text]


def test_mask_private_hides_a_value_after_a_percent_encoded_separator_in_a_query() -> None:
    out = ed.mask_private(["https://a.test/?next=https%3A%2F%2Fdev.example.test%2Fx と x%41dev.example.test"], ["dev.example.test"])
    assert out == [f"https://a.test/?next=https%3A%2F%2F{ed.MASKED}%2Fx と x%41dev.example.test"]


def test_mask_private_treats_a_backslash_in_a_unc_path_as_a_separator() -> None:
    out = ed.mask_private(["`\\\\dev.example.test\\_logs`"], ["dev.example.test"])
    assert out == [f"`\\\\{ed.MASKED}\\_logs`"]


def test_mask_private_hides_a_value_in_underscore_emphasis() -> None:
    out = ed.mask_private(["__dev.example.test__ と a__dev.example.test と dev.example.test__x"], ["dev.example.test"])
    assert out == [f"__{ed.MASKED}__ と a__dev.example.test と dev.example.test__x"]


def test_mask_private_hides_a_multibyte_value_in_a_percent_encoded_url() -> None:
    out = ed.mask_private(["[a](https://x.test/%E6%9C%AC%E7%95%AADB/) と 本番DB"], ["本番DB"])
    assert out == [f"[a](https://x.test/{ed.MASKED}/) と {ed.MASKED}"]


def test_masker_builds_once_and_masks_every_call() -> None:
    mask = ed.masker(["dev.example.test"])
    assert mask(["dev.example.test"]) == [ed.MASKED]
    assert mask(["a と DEV.example.test"]) == [f"a と {ed.MASKED}"]
    assert ed.masker([])(["そのまま"]) == ["そのまま"]


@pytest.mark.parametrize("digits", ["00000065", "1" * 5000], ids=["eight-digits", "too-long"])
def test_mask_private_keeps_a_numeric_reference_that_markdown_does_not_read(digits: str) -> None:
    assert ed.mask_private([f"&#{digits};sample_role"], ["sample_role"]) == [f"&#{digits};{ed.MASKED}"]


def test_mask_private_replaces_the_longer_value_first() -> None:
    assert ed.mask_private(["a.b.c と a.b"], ["a.b", "a.b.c"]) == [f"{ed.MASKED} と {ed.MASKED}"]


def test_mask_private_with_no_values_returns_the_texts_as_they_are() -> None:
    assert ed.mask_private(["そのまま"], []) == ["そのまま"]
    assert functools.partial(ed.mask_private, values=["x"])(["x"]) == [ed.MASKED]


def test_target_unchanged_is_true_for_the_same_number_name_and_targets_while_active() -> None:
    before = ed.definition_of(raw(env("a", targets=("x",))))
    after = ed.definition_of(raw(env("a", targets=("x", "y"))))
    assert ed.target_unchanged(before, after, 0, 0)


def test_target_unchanged_is_false_when_the_numbering_shifts() -> None:
    before = ed.definition_of(raw(env("a"), env("b")))
    after = ed.definition_of(raw(env("b"), env("a")))
    assert not ed.target_unchanged(before, after, 0, 0)


def test_target_unchanged_is_false_when_ended_shrunk_or_unreadable() -> None:
    before = ed.definition_of(raw(env("a", targets=("x", "y"))))
    assert not ed.target_unchanged(before, ed.definition_of(raw(env("a", targets=("x", "y"), ended=ENDED))), 0, 0)
    assert not ed.target_unchanged(before, ed.definition_of(raw(env("a", targets=("x",)))), 0, 1)
    assert not ed.target_unchanged(before, ed.definition_of(b"{"), 0, 0)
    assert not ed.target_unchanged(before, ed.definition_of(raw(env("a"))), 5, 0)


def test_target_unchanged_is_false_when_the_stage_changes() -> None:
    before = ed.definition_of(raw(env("a", stage="development")))
    after = ed.definition_of(raw(env("a", stage="prelaunch")))
    assert not ed.target_unchanged(before, after, 0, 0)


# --- 定義の取得（GitHub の照会。#5037 の受け入れ条件 4・6・7） ---

from ndf.adapters.github import GitHubError  # noqa: E402
from ndf.core import production_merge  # noqa: E402
from ndf.domains.records import environments  # noqa: E402


def project(**branches: str) -> str:
    return json.dumps({"branch_strategy": {"branches": branches}})


def blob(text: str | None) -> dict | None:
    return None if text is None else {"oid": f"oid-{abs(hash(text))}", "object": {"text": text}}


def commit(tip: str, env: str | None, **more: object) -> dict:
    return {"oid": tip, "file": blob(env), **more}


class FakeHub:
    """`GitHub.aliased` の代わり。照会の回数と選択式を記録し、ブランチごとの値を返す。"""

    def __init__(self, default: str = "main", cfg: str | None = None, branches: dict | None = None, fail: bool = False) -> None:
        self.default, self.cfg, self.branches, self.fail = default, cfg, branches or {}, fail
        self.calls: list[dict[str, str]] = []

    def aliased(self, selections: dict[str, str]) -> dict:
        self.calls.append(selections)
        if self.fail:
            raise GitHubError("down")
        out: dict = {}
        for key in selections:
            if key == "start":
                tip, env = self.branches.get(self.default, ("t0", None))
                out[key] = {"name": self.default, "target": commit(tip, env, project=blob(self.cfg))}
            elif key == "base":
                found = self.branches.get(self._ref(selections[key]))
                out[key] = None if found is None else {"target": commit(*found)}
            elif key.startswith("c"):
                out[key] = commit(key, DEV)
        return out

    @staticmethod
    def _ref(selection: str) -> str:
        return selection.split("refs/heads/")[1].split('"')[0]


DEV = raw(env()).decode()


def test_start_of_decides_the_base_from_the_default_branch_settings() -> None:
    assert production_merge.start_branch_of(project(base="develop"), "main") == "develop"
    assert production_merge.start_branch_of(None, "main") == "main"
    assert production_merge.start_branch_of(project(production="main"), "main") == "main"
    assert production_merge.start_branch_of("{}", "main") == "main"
    assert production_merge.start_branch_of("{not json", "main") is None
    assert production_merge.start_branch_of(json.dumps({"branch_strategy": []}), "main") is None
    assert production_merge.start_branch_of(json.dumps({"branch_strategy": {"branches": "x"}}), "main") is None


@pytest.mark.parametrize("base", ["", 3, None, []])
def test_an_invalid_branches_base_does_not_fall_back_to_the_default_branch(base: object) -> None:
    text = json.dumps({"branch_strategy": {"branches": {"production": "main", "base": base}}})
    assert production_merge.start_branch_of(text, "main") is None
    d = environments.current(FakeHub(cfg=text, branches={"main": ("t1", DEV)}))
    assert (d.state, d.cause) == (ed.UNREADABLE, ed.UnreadableCause.settings_broken)


@pytest.mark.parametrize("cfg", [{"branch_strategy": None}, {"branch_strategy": {"branches": None}}], ids=["strategy", "branches"])
def test_an_explicit_null_section_is_broken_settings_not_an_omitted_one(cfg: dict) -> None:
    d = environments.current(FakeHub(cfg=json.dumps(cfg), branches={"main": ("t1", DEV)}))
    assert (d.state, d.cause) == (ed.UNREADABLE, ed.UnreadableCause.settings_broken)


def test_current_reads_the_default_branch_definition_with_one_query() -> None:
    hub = FakeHub(branches={"main": ("t1", DEV)})
    d = environments.current(hub)
    assert (d.state, d.base, d.commit) == (ed.DEFINED, "main", "t1") and len(hub.calls) == 1


def test_current_follows_branches_base_and_reads_it_with_a_second_query() -> None:
    hub = FakeHub(cfg=project(base="develop"), branches={"main": ("t1", None), "develop": ("t2", DEV)})
    d = environments.current(hub)
    assert (d.state, d.base, d.commit) == (ed.DEFINED, "develop", "t2") and len(hub.calls) == 2


def test_current_ignores_the_working_tree_branches_base_and_remote_head(tmp_path, monkeypatch) -> None:
    # 条件 7: 手元の作業場所の定義・設定・refs/remotes/<remote>/HEAD を書き換えても、GitHub の値だけで決まる
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    git_sandbox.sh(tmp_path, "init", "-q", str(root))
    monkeypatch.chdir(root)
    hub = FakeHub(branches={"main": ("t1", None)})
    before = environments.current(hub)
    (root / ".ndf").mkdir()
    (root / ".ndf/environments.json").write_text(DEV)
    (root / ".ndf/project.json").write_text(project(base="evil"))
    git_sandbox.sh(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/evil")
    assert environments.current(hub) == before
    assert (before.state, before.base) == (ed.ABSENT, "main")


@pytest.mark.parametrize(
    ("hub", "cause"),
    [
        (FakeHub(fail=True), ed.UnreadableCause.query_failed),
        (FakeHub(cfg="{broken"), ed.UnreadableCause.settings_broken),
        (FakeHub(cfg=project(base="gone"), branches={"main": ("t1", None)}), ed.UnreadableCause.base_missing),
        (FakeHub(branches={"main": ("t1", "{}")}), ed.UnreadableCause.definition_invalid),
    ],
    ids=["query-failed", "settings-broken", "base-missing", "definition-invalid"],
)
def test_current_is_unreadable_with_its_cause(hub: FakeHub, cause: ed.UnreadableCause) -> None:
    d = environments.current(hub)
    assert (d.state, d.cause, d.environments) == (ed.UNREADABLE, cause, ())
    assert not ed.active_names(d)


def test_current_without_the_file_is_absent() -> None:
    assert environments.current(FakeHub(branches={"main": ("t1", None)})).state == ed.ABSENT


def test_removing_the_definition_empties_the_block_and_unrelated_commits_keep_it() -> None:
    # 条件 6: 定義を消したコミットで有効 0 件になり、定義に触れないコミットでは commit だけが変わる
    principles = PRINCIPLES
    with_def = environments.current(FakeHub(branches={"main": ("t1", DEV)}))
    unrelated = environments.current(FakeHub(branches={"main": ("t2", DEV)}))
    removed = environments.current(FakeHub(branches={"main": ("t3", None)}))
    assert with_def.commit != unrelated.commit
    assert ed.block(principles, with_def) == ed.block(principles, unrelated)
    assert ed.active_names(removed) == frozenset() and ed.block(principles, removed) != ed.block(principles, with_def)


def test_recheck_with_the_same_base_uses_one_query_and_reads_the_listed_commits() -> None:
    before = ed.definition_of(raw(env()), base="main", commit="t1")
    hub = FakeHub(branches={"main": ("t9", DEV)})
    now, past = environments.recheck_definitions(hub, before, ["c1"])
    assert now is not None and now.commit == "t9" and set(past) == {"c1"} and len(hub.calls) == 1


def test_recheck_with_a_new_base_reads_it_with_one_more_query() -> None:
    before = ed.definition_of(raw(env()), base="main", commit="t1")
    hub = FakeHub(cfg=project(base="develop"), branches={"main": ("t1", DEV), "develop": ("t2", DEV)})
    now, _ = environments.recheck_definitions(hub, before)
    assert now is not None and now.base == "develop" and len(hub.calls) == 2


def test_recheck_returns_none_when_the_query_fails() -> None:
    before = ed.definition_of(raw(env()), base="main", commit="t1")
    assert environments.recheck_definitions(FakeHub(fail=True), before) == (None, {})


def test_check_file_is_none_for_a_missing_file_and_lists_problems_for_a_bad_one(tmp_path) -> None:
    assert environments.check_file(tmp_path / "none.json") is None
    good, bad = tmp_path / "good.json", tmp_path / "bad.json"
    good.write_bytes(raw(env()))
    bad.write_bytes(b"{}")
    assert environments.check_file(good) == [] and environments.check_file(bad)


def test_check_file_tells_an_unreadable_path_from_a_missing_one(tmp_path) -> None:
    found = environments.check_file(tmp_path)  # ディレクトリは欠落ではない
    assert found and "読めない" in found[0]
