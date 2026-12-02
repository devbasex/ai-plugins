"""ルールセット変更の許可の記録（`ndf.core.ruleset_permission`）のテスト。

許可の記録が無い・識別子が違う・提示のハッシュが違う・書いた人が管理者でない・編集された、のどれでも信用しない（#5099 の受け入れ条件 4）。
"""

from __future__ import annotations

import hashlib

import pytest

from ndf.core import ruleset_permission as rp

REPO_SCOPE = rp.Scope(repo="o/r", org=None, ruleset_id=7)
ORG_SCOPE = rp.Scope(repo="o/r", org="acme", ruleset_id=9)
CURRENT = [{"type": "merge_queue", "parameters": {"grouping_strategy": "HEADGREEN"}}]
ADDED = [{"type": "merge_queue", "parameters": {"grouping_strategy": "ALLGREEN"}}]


REACH = rp.RulesetReach(conditions={"ref_name": {"include": ["~DEFAULT_BRANCH"]}}, branches={"o/r": ("main",)}, complete=True)
ANSWERED_AT = "2026-12-02T10:00:00+09:00"
EVIDENCE_URL = "https://github.com/o/r/pull/1#issuecomment-1"


def _shown(scope=REPO_SCOPE, change="c1", **kw):
    base = dict(scope=scope, change=change, kind="A", added=ADDED, impact="o/r の main だけ", base="main", reach=REACH)
    base.update(kw)
    return rp.Shown(**base)


def _given(shown_hash, scope=REPO_SCOPE, change="c1", route="chat", **kw):
    fields = {"by": "alice", "answered_at": ANSWERED_AT}
    if route != "chat":
        fields = {"by": "alice", "evidence": EVIDENCE_URL}
    fields.update(kw)
    if route == "chat" and "original" not in fields:
        fields["original"] = _original(shown_hash, change, scope, fields["by"])
    return rp.Given(shown_hash=shown_hash, change=change, scope=scope, route=route, **fields)


def _original(shown_hash, change="c1", scope=REPO_SCOPE, by="alice"):
    """会話の回答の原文。承認の文だけを、前後の空白と改行の折り返しを付けて返したもの。"""
    return "  " + rp.approval_statement(shown_hash, change, scope, by).replace(" ", "\n", 1) + "\n"


def _evidence_ok(url, by, shown_hash, change, scope, answer):
    return url == EVIDENCE_URL


def _trusted(comments, shown_hash, change, scope, admins, verify=_evidence_ok):
    return rp.trusted_permission(comments, shown_hash, change, scope, admins, verify)


def _comment(body, cid=1, author="alice", author_id=10, edited=None, created_edit=False, created_at="2026-12-02T01:00:00Z"):
    return rp.CommentEdit(cid, author, author_id, body, f"https://x/{cid}", edited, created_edit, created_at)


def _admins(*names):
    return lambda login: login in names


def test_digest_is_stable_and_key_order_free():
    assert rp.ruleset_digest({"a": 1, "b": 2}) == rp.ruleset_digest({"b": 2, "a": 1})
    assert len(rp.ruleset_digest("x")) == 16 and len(rp.ruleset_digest("x", 64)) == 64
    assert rp.ruleset_digest("x") != rp.ruleset_digest("y")


def test_rules_hash_is_full_length_and_follows_content():
    assert len(rp.rules_hash(CURRENT)) == 64
    assert rp.rules_hash(CURRENT) == rp.rules_hash(list(CURRENT))
    assert rp.rules_hash(CURRENT) != rp.rules_hash(ADDED)


def test_change_id_same_input_same_value_and_differs_by_each_part():
    base = rp.change_id(REPO_SCOPE, CURRENT, ADDED, REACH)
    assert len(base) == 16
    assert base == rp.change_id(REPO_SCOPE, tuple(CURRENT), tuple(ADDED), REACH)
    assert base != rp.change_id(rp.Scope("o/r", None, 8), CURRENT, ADDED, REACH)  # ID
    assert base != rp.change_id(rp.Scope("o/r", "acme", 7), CURRENT, ADDED, REACH)  # 組織名
    assert base != rp.change_id(REPO_SCOPE, [*CURRENT, {"type": "x"}], ADDED, REACH)  # 今の規則が変わった
    assert base != rp.change_id(REPO_SCOPE, CURRENT, [{"type": "y"}], REACH)  # 足す規則が違う


def test_change_id_follows_reach_even_when_rules_do_not_change():
    """規則を変えずに適用範囲（条件・対象のリポジトリ）が広がれば、別の識別子になる（既存の許可が効かない）。"""
    base = rp.change_id(ORG_SCOPE, CURRENT, ADDED, REACH)
    wider = REACH._replace(branches={"o/r": ["main"], "o/other": ["main"]})
    assert base != rp.change_id(ORG_SCOPE, CURRENT, ADDED, wider)
    assert base != rp.change_id(ORG_SCOPE, CURRENT, ADDED, REACH._replace(conditions={"ref_name": {"include": ["~ALL"]}}))
    assert base == rp.change_id(ORG_SCOPE, CURRENT, ADDED, rp.RulesetReach(REACH.conditions, {"o/r": ["main"]}, True))
    repo = rp.change_id(REPO_SCOPE, CURRENT, ADDED, REACH)
    assert repo != rp.change_id(REPO_SCOPE, CURRENT, ADDED, REACH._replace(conditions={"ref_name": {"include": ["~ALL"]}}))


@pytest.mark.parametrize(
    "branches",
    [
        {"o/r": ["main"], "o/other": ["main"]},  # 対象のリポジトリに別のリポジトリが足されている
        {"o/other": ["main"]},  # 対象のリポジトリでない
        {"o/r": ["main"], "O/R": ["main"]},  # 同じリポジトリが 2 件
    ],
)
def test_repo_scope_reach_must_be_exactly_the_scope_repo(branches):
    """リポジトリのルールセットの適用先は、対象のリポジトリ 1 件だけ。違えば識別子も提示も作らない（r9-3）。"""
    reach = REACH._replace(branches=branches)
    with pytest.raises(rp.UnresolvedReach):
        rp.change_id(REPO_SCOPE, CURRENT, ADDED, reach)
    with pytest.raises(rp.UnresolvedReach):
        rp.reach_digest(REPO_SCOPE, reach)
    with pytest.raises(rp.UnresolvedReach):
        rp.render_presentation(_shown(reach=reach))
    rp.change_id(ORG_SCOPE, CURRENT, ADDED, reach)  # 組織のルールセットは複数のリポジトリへ当たる


def test_repo_scope_reach_compares_repo_name_like_the_scope():
    """対象のリポジトリ名の比べ方は、対象の比べ方（大文字と小文字を区別しない）と同じ。"""
    assert rp.change_id(REPO_SCOPE, CURRENT, ADDED, REACH._replace(branches={"O/R": ["main"]}))


def test_reach_follows_resolved_branches_when_conditions_are_symbolic():
    """`~DEFAULT_BRANCH` のように条件が同じでも、解決したブランチが違えば別の適用範囲・識別子・提示になる（r8-1）。"""
    renamed = REACH._replace(branches={"o/r": ["trunk"]})
    assert rp.reach_digest(REPO_SCOPE, REACH) != rp.reach_digest(REPO_SCOPE, renamed)
    assert rp.change_id(REPO_SCOPE, CURRENT, ADDED, REACH) != rp.change_id(REPO_SCOPE, CURRENT, ADDED, renamed)
    shown = rp.render_presentation(_shown())
    assert rp.presentation_hash(shown) != rp.presentation_hash(rp.render_presentation(_shown(reach=renamed)))
    more = REACH._replace(branches={"o/r": ["main", "release"]})
    assert rp.change_id(REPO_SCOPE, CURRENT, ADDED, REACH) != rp.change_id(REPO_SCOPE, CURRENT, ADDED, more)


def test_reach_accepts_a_repo_whose_branches_were_read_and_none_matched():
    """組織のルールセットで、読み終えて条件のブランチを持たないリポジトリ（空の一覧）は止めずにハッシュへ入れる（r9-4）。
    そのリポジトリに当たるブランチができる・リポジトリが外れると別の値になる。"""
    reach = rp.RulesetReach({"ref_name": {"include": ["refs/heads/x"]}}, {"o/a": ["x"], "o/b": []}, True)
    base = rp.change_id(ORG_SCOPE, CURRENT, ADDED, reach)
    assert rp.reach_digest(ORG_SCOPE, reach) != rp.reach_digest(ORG_SCOPE, reach._replace(branches={"o/a": ["x"], "o/b": ["x"]}))
    assert base != rp.change_id(ORG_SCOPE, CURRENT, ADDED, reach._replace(branches={"o/a": ["x"]}))
    rp.render_presentation(_shown(scope=ORG_SCOPE, reach=reach))


def test_reach_lists_of_strings_are_order_independent():
    """リポジトリ・ブランチの列挙順が変わっても、適用範囲のハッシュと識別子は同じ。"""
    a = rp.RulesetReach({"ref_name": {"include": ["x", "y"]}}, {"o/a": ["x", "y"], "o/b": ["y"]}, True)
    b = rp.RulesetReach({"ref_name": {"include": ["y", "x"]}}, {"o/b": ["y"], "o/a": ["y", "x"]}, True)
    assert rp.reach_digest(ORG_SCOPE, a) == rp.reach_digest(ORG_SCOPE, b)
    assert rp.change_id(ORG_SCOPE, CURRENT, ADDED, a) == rp.change_id(ORG_SCOPE, CURRENT, ADDED, b)
    assert rp.reach_digest(ORG_SCOPE, a) != rp.reach_digest(ORG_SCOPE, a._replace(branches={"o/a": ["x", "y"]}))


def test_change_id_includes_removed_checks_of_change_c():
    """変更 C で外すチェックと発行元が識別子に入る。外す対象が違えば別の識別子。"""
    a = [{"context": "ndf-release-config", "integration_id": 424242}]
    b = [{"context": "ndf-release-config", "integration_id": 99}]
    base = rp.change_id(REPO_SCOPE, CURRENT, [], REACH, a)
    assert base == rp.change_id(REPO_SCOPE, CURRENT, [], REACH, list(a))
    assert base != rp.change_id(REPO_SCOPE, CURRENT, [], REACH, b)
    assert base != rp.change_id(REPO_SCOPE, CURRENT, [], REACH)


def test_change_id_of_org_ruleset_ignores_target_repo():
    a = rp.change_id(rp.Scope("o/r1", "acme", 9), CURRENT, ADDED, REACH)
    assert a == rp.change_id(rp.Scope("o/r2", "acme", 9), CURRENT, ADDED, REACH)
    assert a != rp.change_id(rp.Scope("o/r1", "other", 9), CURRENT, ADDED, REACH)


def test_presentation_roundtrip():
    shown = _shown(ORG_SCOPE)._replace(
        disclose_pin=True, workflow_repo="acme/ci", workflow_path="x/ndf-release-queue-check.yml", workflow_sha="abc"
    )
    body = rp.render_presentation(shown)
    rec = rp.parse_ruleset_record(body, rp.PRESENTATION_MARK)
    assert rec is not None
    assert rec.fields["変更"] == "c1"
    assert rp.record_scope(rec) == ORG_SCOPE
    assert rec.lossless("固定先の SHA") == "abc"
    assert rec.fields["適用範囲のハッシュ"] == rp.reach_digest(REPO_SCOPE, REACH)
    assert rp.presentation_hash(body) != rp.presentation_hash(body + " ")


def test_parse_record_rejects_wrong_marker_missing_field_and_non_leading_marker():
    body = rp.render_presentation(_shown())
    assert rp.parse_ruleset_record(body, rp.PERMISSION_MARK) is None
    assert rp.parse_ruleset_record(body.replace("変更: c1\n", ""), rp.PRESENTATION_MARK) is None
    assert rp.parse_ruleset_record("手で書いた\n" + body, rp.PRESENTATION_MARK) is None
    assert rp.parse_ruleset_record("", rp.PRESENTATION_MARK) is None


def test_values_cannot_inject_lines():
    """値の改行で別の欄を偽造しても、欄は書いた値のまま。"""
    shown_hash = "h" * 64
    rec = rp.parse_ruleset_record(rp.render_permission(_given(shown_hash, by="a\n識別子: evil\n提示のハッシュ: other")), rp.PERMISSION_MARK)
    assert rec is not None
    assert rec.fields["識別子"] == "c1" and rec.fields["提示のハッシュ"] == shown_hash
    with pytest.raises(ValueError):
        rp.render_permission(_given(shown_hash, answered_at="10:00\n識別子: evil\n提示のハッシュ: other"))
    shown = rp.parse_ruleset_record(rp.render_presentation(_shown(impact="x\n足す規則: []\n影響: y")), rp.PRESENTATION_MARK)
    assert shown is not None and shown.lossless("影響") == "x\n足す規則: []\n影響: y"
    assert shown.data("足す規則") == ADDED


@pytest.mark.parametrize("route", rp.ROUTES)
def test_trusted_permission_accepts_every_route(route):
    h = "a" * 64
    c = _comment(rp.render_permission(_given(h, route=route)))
    got = _trusted([c], h, "c1", REPO_SCOPE, _admins("alice"))
    assert got is not None and got.comment_id == 1 and got.url == "https://x/1" and got.author == "alice"
    assert got.fields["経路"] == route


def test_trusted_permission_picks_newest_and_asks_each_author_once():
    h = "a" * 64
    body = rp.render_permission(_given(h))
    asked = []

    def is_admin(login):
        asked.append(login)
        return login == "alice"

    comments = [_comment(body, cid=i, author=a) for i, a in [(1, "alice"), (2, "alice"), (5, "bob"), (6, "bob"), (9, "bob"), (3, "alice")]]
    got = _trusted(comments, h, "c1", REPO_SCOPE, is_admin)
    assert got is not None and got.comment_id == 3 and asked == ["bob", "alice"]
    asked.clear()
    got = _trusted([_comment(body, cid=i) for i in (5, 9, 2)], h, "c1", REPO_SCOPE, lambda a: asked.append(a) or True)
    assert got is not None and got.comment_id == 9 and asked == ["alice"]


H = "a" * 64


@pytest.mark.parametrize(
    "case",
    [
        "no_comment",
        "other_change",
        "other_hash",
        "not_admin",
        "edited",
        "created_edit",
        "other_org",
        "other_ruleset",
        "no_marker",
        "bad_route",
        "gate_without_evidence",
        "chat_without_quote",
        "chat_with_evidence",
        "chat_without_original_hash",
        "approver_not_admin",
        "gate_evidence_unverified",
    ],
)
def test_trusted_permission_refuses(case):
    body = rp.render_permission(_given(H))
    kw, change, shown_hash, scope, admins = {}, "c1", H, ORG_SCOPE if case == "other_org" else REPO_SCOPE, _admins("alice")
    if case == "no_comment":
        comments = []
    else:
        if case == "other_change":
            change = "c2"
        elif case == "other_hash":
            shown_hash = "b" * 64
        elif case == "not_admin":
            admins = _admins("bob")
        elif case == "edited":
            kw["edited"] = "2026-12-02T00:00:00Z"
        elif case == "created_edit":
            kw["created_edit"] = True
        elif case == "other_ruleset":
            scope = rp.Scope("o/r", None, 8)
        elif case == "no_marker":
            body = body.replace(rp.PERMISSION_MARK, "")
        elif case == "bad_route":
            body = body.replace("経路: chat", "経路: slack")
        elif case == "gate_without_evidence":
            body = rp.render_permission(_given(H, route="design_gate", evidence=""))
        elif case == "chat_without_quote":
            body = "\n".join(ln for ln in body.splitlines() if not ln.startswith("回答の抜粋: "))
        elif case == "chat_with_evidence":
            body = rp.render_permission(_given(H, evidence="https://x/e"))
        elif case == "chat_without_original_hash":
            body = "\n".join(ln for ln in body.splitlines() if not ln.startswith("原文のハッシュ: "))
        elif case == "approver_not_admin":
            body = rp.render_permission(_given(H, by="mallory"))
        elif case == "gate_evidence_unverified":
            body = rp.render_permission(_given(H, route="design_gate", evidence="https://x/forged"))
        comments = [_comment(body, **kw)]
    assert _trusted(comments, shown_hash, change, scope, admins) is None


def test_trusted_permission_org_scope_requires_matching_org():
    given = _given(H, scope=ORG_SCOPE)
    c = _comment(rp.render_permission(given))
    assert _trusted([c], H, "c1", ORG_SCOPE, _admins("alice")) is not None
    assert _trusted([c], H, "c1", rp.Scope("o/r", "other", 9), _admins("alice")) is None
    assert _trusted([c], H, "c1", REPO_SCOPE, _admins("alice")) is None


def test_admin_is_judged_by_comment_author_and_by_named_approver():
    """コメントの書き手と、回答した人（承認者）の両方が管理者でなければ許可にならない。"""
    given = _given(H, by="mallory")
    c = _comment(rp.render_permission(given), author="mallory")
    seen = []
    assert _trusted([c], H, "c1", REPO_SCOPE, lambda login: seen.append(login) or False) is None
    assert seen == ["mallory"]
    bot = _comment(rp.render_permission(_given(H, by="alice")), author="bot")
    assert _trusted([bot], H, "c1", REPO_SCOPE, _admins("bot")) is None  # 書き手だけが管理者
    assert _trusted([bot], H, "c1", REPO_SCOPE, _admins("bot", "alice")) is not None


def test_gate_evidence_is_verified_by_caller_with_approver_hash_and_target():
    """ゲートの証跡は、呼び手が承認者・提示のハッシュ・識別子・対象を確認した結果が真のときだけ数える。検証の手段が無ければ数えない。"""
    c = _comment(rp.render_permission(_given(H, route="design_gate")))
    calls = []

    def verify(url, by, shown_hash, change, scope, answer):
        calls.append((url, by, shown_hash, change, scope))
        return True

    assert rp.trusted_permission([c], H, "c1", REPO_SCOPE, _admins("alice")) is None
    assert rp.trusted_permission([c], H, "c1", REPO_SCOPE, _admins("alice"), verify) is not None
    assert calls == [(EVIDENCE_URL, "alice", H, "c1", REPO_SCOPE)]
    assert rp.trusted_permission([c], H, "c1", REPO_SCOPE, _admins("alice"), lambda *a: False) is None


def test_gate_evidence_is_not_fetched_for_non_admin_writers():
    c = _comment(rp.render_permission(_given(H, route="release_gate")))
    asked = []
    assert rp.trusted_permission([c], H, "c1", REPO_SCOPE, _admins(), lambda *a: asked.append(a) or True) is None
    assert asked == []


def _chat_comment(body_given):
    return _comment(rp.render_permission(body_given))


@pytest.mark.parametrize("quote_text", ["", "   ", "\n\n", "許可します", "いいえ、許可しません", "はい"])
def test_chat_answer_must_be_the_approval_statement(quote_text):
    """空白だけ・承認でない・提示と対象に結び付かない文は、会話での許可にならない。"""
    body = rp.render_permission(_given(H))
    rec = rp.parse_ruleset_record(body, rp.PERMISSION_MARK)
    assert rec is not None
    forged = body.replace(rec.fields["回答の抜粋"], rp._code_span(quote_text))
    assert forged != body
    assert _trusted([_comment(forged)], H, "c1", REPO_SCOPE, _admins("alice")) is None


def test_chat_statement_binds_hash_change_target_and_approver():
    """承認の文は、提示のハッシュ・識別子・対象・承認者を含む。別の提示・別の対象・別の人の文は流用できない。"""
    stmt = rp.approval_statement(H, "c1", REPO_SCOPE, "alice")
    assert H in stmt and "c1" in stmt and "alice" in stmt and "\n" not in stmt
    assert stmt != rp.approval_statement("b" * 64, "c1", REPO_SCOPE, "alice")
    assert stmt != rp.approval_statement(H, "c2", REPO_SCOPE, "alice")
    assert stmt != rp.approval_statement(H, "c1", ORG_SCOPE, "alice")
    assert stmt != rp.approval_statement(H, "c1", REPO_SCOPE, "bob")
    assert stmt == rp.approval_statement(H, "c1", rp.Scope("O/R", None, 7), "alice")  # 対象の比べ方は trusted と同じ
    c = _comment(rp.render_permission(_given("b" * 64)))
    assert _trusted([c], H, "c1", REPO_SCOPE, _admins("alice")) is None  # 提示のハッシュが違う回答


def test_chat_posts_only_the_approval_excerpt_and_hash_of_the_original():
    """コメントへ載せるのは承認の文と日時だけ。回答の全文は載せず、アクセスを制限した保存先に置いてハッシュで結ぶ。"""
    body = rp.render_permission(_given(H))
    rec = rp.parse_ruleset_record(body, rp.PERMISSION_MARK)
    assert rec is not None
    assert rec.lossless("回答の抜粋") == rp.approval_statement(H, "c1", REPO_SCOPE, "alice") + "\n" + ANSWERED_AT
    assert rec.fields["原文のハッシュ"] == hashlib.sha256(_original(H).encode()).hexdigest()
    assert "回答の原文" not in body
    longer = body.replace("\\n" + ANSWERED_AT, "\\n" + ANSWERED_AT + "\\n機密の相談内容")
    assert longer != body and _trusted([_comment(longer)], H, "c1", REPO_SCOPE, _admins("alice")) is None


def _intent(**kw):
    base = dict(
        scope=REPO_SCOPE,
        change="c1",
        expected=rp.rules_hash(ADDED),
        before_path=".ndf/queue-setup/o/r/7/c1-before.json",
        before_sha256="s" * 64,
        permission_url="https://x/p",
    )
    base.update(kw)
    return rp.Intent(**base)


def _applied(**kw):
    base = dict(
        scope=REPO_SCOPE,
        change="c1",
        permission_url="https://x/p",
        route="chat",
        before_path="p",
        applied_at="2026-12-02T10:00:00+09:00",
        source="applied",
    )
    base.update(kw)
    return rp.Applied(**base)


def test_intent_with_and_without_inline_before():
    inline = rp.render_ruleset_intent(_intent(before_json='{"a": 1}'), may_disclose=True)
    assert "<details>" in inline and '{"a": 1}' in inline
    assert "<details>" not in rp.render_ruleset_intent(_intent())
    rec = rp.parse_ruleset_record(inline, rp.INTENT_MARK)
    assert rec is not None and rec.fields["期待値のハッシュ"] == rp.rules_hash(ADDED) and rec.fields["許可"] == "https://x/p"


def test_applied_roundtrip():
    rec = rp.parse_ruleset_record(rp.render_applied(_applied(source="observed")), rp.APPLIED_MARK)
    assert rec is not None and rec.fields["結果の種類"] == "observed" and rec.fields["経路"] == "chat"


@pytest.mark.parametrize(
    "mark, render",
    [(rp.INTENT_MARK, lambda: rp.render_ruleset_intent(_intent())), (rp.APPLIED_MARK, lambda: rp.render_applied(_applied()))],
)
def test_trusted_record_accepts_viewer_comment(mark, render):
    c = _comment(render(), author_id=42)
    got = rp.trusted_record([c], mark, 42, "c1", REPO_SCOPE, "https://x/p")
    assert got is not None and got.comment_id == 1


@pytest.mark.parametrize("case", ["other_viewer", "edited", "created_edit", "other_url", "other_change", "other_scope", "wrong_mark"])
def test_trusted_record_refuses(case):
    kw, viewer, change, scope, url, mark = {}, 42, "c1", REPO_SCOPE, "https://x/p", rp.INTENT_MARK
    if case == "other_viewer":
        viewer = 43
    elif case == "edited":
        kw["edited"] = "2026-12-02T00:00:00Z"
    elif case == "created_edit":
        kw["created_edit"] = True
    elif case == "other_url":
        url = "https://x/other"
    elif case == "other_change":
        change = "c2"
    elif case == "other_scope":
        scope = ORG_SCOPE
    elif case == "wrong_mark":
        mark = rp.APPLIED_MARK
    c = _comment(rp.render_ruleset_intent(_intent()), author_id=42, **kw)
    assert rp.trusted_record([c], mark, viewer, change, scope, url) is None


def test_record_scope_skips_non_ascii_digit_ruleset_id():
    rec = rp.Record({"リポジトリ": "o/r", "組織": "-", "ルールセット": "²"})
    assert rp.record_scope(rec) is None


def test_lossless_fields_restore_path_spaces():
    shown = _shown()._replace(workflow_repo="a/b", workflow_path="x  y/z.yml", workflow_sha="s", disclose_pin=True)
    rec = rp.parse_ruleset_record(rp.render_presentation(shown), rp.PRESENTATION_MARK)
    assert rec is not None and rec.lossless("固定先のパス") == "x  y/z.yml"


MARKDOWN_VALUES = [
    "x/[a](http://evil)_y_.yml",
    "**bold** `code` <b>t</b> ~~s~~ ![i](u) @someone :smile: $x$ | a",
    'back\\slash \\u0041 "q"  two  spaces',
    "改行\nの\u2028値\x85",
    "```fence```\n# heading\n- item",
]


@pytest.mark.parametrize("value", MARKDOWN_VALUES)
def test_markdown_syntax_in_values_is_shown_literally_and_read_back_unchanged(value):
    """Markdown の構文を含む値でも、表示は 1 つのコードスパンで文字どおりになり、読み戻して同じ値が得られる。"""
    shown = _shown(
        impact=value, base=value, added=[{"type": "x", "parameters": {"v": value}}], removed=[{"context": value, "integration_id": 1}]
    )
    shown = shown._replace(kind="C", workflow_repo=value, workflow_path=value, workflow_sha=value, disclose_pin=True)
    body = rp.render_presentation(shown)
    rec = rp.parse_ruleset_record(body, rp.PRESENTATION_MARK)
    assert rec is not None
    for head in ("影響", "本番ブランチ", "固定先のリポジトリ", "固定先のパス", "固定先の SHA"):
        assert rec.lossless(head) == value
        raw = rec.fields[head]
        assert raw.startswith("`") and raw.endswith("`") and "`" not in raw[1:-1]  # コードスパン 1 つ。中に Markdown を解釈させる文字は無い
    assert rec.data("足す規則") == [{"type": "x", "parameters": {"v": value}}]
    assert rec.data("外すチェック") == [{"context": value, "integration_id": 1}]
    plain = _shown(kind="C", removed=[{"context": "c", "integration_id": 1}])._replace(
        workflow_repo="r", workflow_path="p", workflow_sha="s", disclose_pin=True
    )
    assert len(body.splitlines()) == len(rp.render_presentation(plain).splitlines())  # 値の中の改行が行を増やさない


def test_markdown_in_scope_names_and_approver_roundtrips():
    scope = rp.Scope("o/r_*x*", "ac_me", 9)
    rec = rp.parse_ruleset_record(rp.render_permission(_given(H, scope=scope, by="a_b")), rp.PERMISSION_MARK)
    assert rec is not None and rp.record_scope(rec) == scope and rec.lossless("回答した人") == "a_b"
    assert rp.record_scope(rp.parse_ruleset_record(rp.render_permission(_given(H)), rp.PERMISSION_MARK)) == REPO_SCOPE


def test_unicode_line_separators_roundtrip():
    value = "はい\u2028続き\x85さらに\u2029末尾"
    rec = rp.parse_ruleset_record(rp.render_presentation(_shown(impact=value)), rp.PRESENTATION_MARK)
    assert rec is not None and rec.lossless("影響") == value


def test_chat_permission_with_truncated_excerpt_is_not_trusted():
    body = rp.render_permission(_given(H))
    rec = rp.parse_ruleset_record(body, rp.PERMISSION_MARK)
    assert rec is not None
    raw = rec.fields["回答の抜粋"]
    assert _trusted([_comment(body.replace(raw, raw[:-1]))], H, "c1", REPO_SCOPE, _admins("alice")) is None


def test_record_scope_skips_ruleset_id_beyond_int_digit_limit():
    rec = rp.Record({"リポジトリ": "o/r", "組織": "-", "ルールセット": "9" * 5000})
    assert rp.record_scope(rec) is None


def test_chat_permission_with_deeply_nested_excerpt_is_skipped_not_raised():
    lines = rp.render_permission(_given(H)).splitlines()
    idx = next(i for i, ln in enumerate(lines) if ln.startswith("回答の抜粋: "))
    for nested in ("[" * 100000, "`" + "[" * 100000 + "`", "`" + "[" * 100000 + "]" * 100000 + "`"):
        body = "\n".join([*lines[:idx], "回答の抜粋: " + nested, *lines[idx + 1 :]])
        assert _trusted([_comment(body)], H, "c1", REPO_SCOPE, _admins("alice")) is None


def test_change_c_presentation_shows_removed_checks_and_issuers_and_hash_follows_them():
    """変更 C では、外すチェックと発行元が提示に機械可読で出て、提示のハッシュ（許可が結ぶ値）に入る。"""
    a = [{"context": "ndf-release-config", "integration_id": 424242}]
    b = [{"context": "ndf-release-config", "integration_id": 99}]
    shown = _shown(kind="C", added=[], removed=a)
    body = rp.render_presentation(shown)
    rec = rp.parse_ruleset_record(body, rp.PRESENTATION_MARK)
    assert rec is not None and rec.data("外すチェック") == a and rec.data("足す規則") == []
    assert rp.presentation_hash(body) != rp.presentation_hash(rp.render_presentation(_shown(kind="C", added=[], removed=b)))


@pytest.mark.parametrize(
    "kind, removed", [("C", []), ("A", [{"context": "x", "integration_id": 1}]), ("B", [{"context": "x", "integration_id": 1}])]
)
def test_removed_checks_belong_to_change_c_only(kind, removed):
    with pytest.raises(ValueError):
        rp.render_presentation(_shown(kind=kind, removed=removed))


def test_presentation_hash_follows_reach_hash():
    other = _shown(scope=ORG_SCOPE, reach=REACH._replace(branches={"o/r": ["main"], "o/x": ["main"]}))
    base = rp.presentation_hash(rp.render_presentation(_shown(scope=ORG_SCOPE)))
    assert base != rp.presentation_hash(rp.render_presentation(other))


def test_before_json_is_posted_only_where_disclosure_is_confirmed_restricted():
    """変更前の JSON の原文は、公開範囲が確かめられた書き先にだけ載せる。不明なら（既定）ハッシュだけにする。"""
    intent = _intent(before_json='{"conditions": {"secret_id": 123}}')
    default = rp.render_ruleset_intent(intent)
    assert "secret_id" not in default and "<details>" not in default and "s" * 64 in default
    allowed = rp.render_ruleset_intent(intent, may_disclose=True)
    assert "secret_id" in allowed and "<details>" in allowed
    assert rp.parse_ruleset_record(default, rp.INTENT_MARK) is not None


@pytest.mark.parametrize(
    "scope, private, expect",
    [
        (REPO_SCOPE, True, True),
        (REPO_SCOPE, False, False),
        (REPO_SCOPE, None, False),  # 公開範囲が不明
        (ORG_SCOPE, True, False),  # 組織のルールセットは適用条件や資源 ID を含み得る
    ],
)
def test_before_disclosable(scope, private, expect):
    assert rp.before_disclosable(scope, private) is expect


def _gate_comment(cid, created_at):
    return _comment(rp.render_permission(_given(H, route="design_gate")), cid=cid, created_at=created_at)


def test_gate_evidence_verifier_receives_the_answer_comment_and_route():
    """同じ証跡の URL を指す回答が複数あっても、呼び手は回答ごとの ID・作成時刻・経路で区別して確かめられる（r6-3）。"""
    seen = []

    def verify(url, by, shown_hash, change, scope, answer):
        seen.append(answer)
        return answer.created_at > "2026-12-02T00:30:00Z"  # 証跡（00:30）より後に書かれた回答だけを数える

    early, late = _gate_comment(5, "2026-12-02T00:10:00Z"), _gate_comment(3, "2026-12-02T01:00:00Z")
    got = rp.trusted_permission([early, late], H, "c1", REPO_SCOPE, _admins("alice"), verify)
    assert got is not None and got.comment_id == 3
    assert seen == [
        rp.Answer(5, "https://x/5", "2026-12-02T00:10:00Z", "design_gate"),
        rp.Answer(3, "https://x/3", "2026-12-02T01:00:00Z", "design_gate"),
    ]


def test_gate_answer_without_creation_time_is_not_counted():
    """作成時刻が無い回答は、証跡が回答より前にあるかを確かめられないので数えない（確かめる手段も呼ばない）。"""
    asked = []
    c = _gate_comment(1, None)
    assert rp.trusted_permission([c], H, "c1", REPO_SCOPE, _admins("alice"), lambda *a: asked.append(a) or True) is None
    assert asked == []


@pytest.mark.parametrize(
    "reach",
    [
        None,
        {"conditions": {}, "repos": ["o/r"]},  # 型が違う（取得が済んだかを表せない）
        rp.RulesetReach({"ref_name": {"include": ["~DEFAULT_BRANCH"]}}, {"o/r": ["main"]}, False),  # 途中までの一覧
        rp.RulesetReach(None, {"o/r": ["main"]}, True),  # 条件を取得できていない
        rp.RulesetReach({"ref_name": {}}, None, True),  # 適用先を取得できていない
        rp.RulesetReach({"ref_name": {}}, ["o/r"], True),  # ブランチを解決していない（リポジトリだけの一覧）
        rp.RulesetReach({"ref_name": {}}, {}, True),  # 適用先が 0 件（対象のリポジトリすら無い）
        rp.RulesetReach({"ref_name": {}}, {"o/r": ["main"], None: ["main"]}, True),  # 不明な適用先
        rp.RulesetReach({"ref_name": {}}, {"o/r": ["main"], "": ["main"]}, True),
        rp.RulesetReach({"ref_name": {"include": ["~DEFAULT_BRANCH"]}}, {"o/r": None}, True),  # ブランチをまだ読んでいない
        rp.RulesetReach({"ref_name": {"include": ["refs/heads/x"]}}, {"o/r": ["x"], "o/s": []}, False),  # 読んでいる途中
        rp.RulesetReach({"ref_name": {}}, {"o/r": ["main", ""]}, True),  # 不明なブランチ
        rp.RulesetReach({"ref_name": {}}, {"o/r": "main"}, True),  # 一覧でない
    ],
)
def test_unresolved_reach_stops_before_making_an_id_or_presentation(reach):
    """適用先を全部解決できたときだけ識別子と提示を作る。取得漏れ・不明な適用先はハッシュにせず止まる（r6-4）。"""
    with pytest.raises(rp.UnresolvedReach):
        rp.change_id(REPO_SCOPE, CURRENT, ADDED, reach)
    with pytest.raises(rp.UnresolvedReach):
        rp.render_presentation(_shown(reach=reach))
    with pytest.raises(rp.UnresolvedReach):
        rp.reach_digest(REPO_SCOPE, reach)


@pytest.mark.parametrize(
    "given, expect",
    [
        ("2026-12-02T10:00:00+09:00", "2026-12-02T10:00:00+09:00"),
        ("2026-12-02T01:00:00Z", "2026-12-02T01:00:00+00:00"),
        ("2026-12-02 10:00+09:00", "2026-12-02T10:00:00+09:00"),
        ("2026-12-02T10:00:00.123456+09:00", "2026-12-02T10:00:00+09:00"),
    ],
)
def test_answered_at_is_parsed_and_written_in_one_format(given, expect):
    """回答の日時は日時として解析し、秒までの ISO 8601（時差付き）で書く（r6-5）。"""
    rec = rp.parse_ruleset_record(rp.render_permission(_given(H, answered_at=given)), rp.PERMISSION_MARK)
    assert rec is not None and rec.lossless("回答の抜粋").split("\n")[1] == expect


@pytest.mark.parametrize("value", ["", "   ", "昨日", "10:00", "2026-12-02", "2026-12-02 10:00", "2026-12-02T10:00:00+09:00 追記"])
def test_answered_at_that_is_not_a_timezone_aware_datetime_is_refused(value):
    """日時でない文字列・時差の無い日時は書かない（r6-5）。"""
    with pytest.raises(ValueError):
        rp.render_permission(_given(H, answered_at=value))


@pytest.mark.parametrize("second", ["昨日の夜", "2026-12-02 10:00", "2026-12-02T10:00:00.5+09:00", "2026-12-02T01:00:00Z"])
def test_chat_record_whose_time_line_is_not_the_written_format_is_not_trusted(second):
    """抜粋の 2 行目が決めた形式の日時でない記録は、許可として数えない（r6-5）。"""
    body = rp.render_permission(_given(H))
    rec = rp.parse_ruleset_record(body, rp.PERMISSION_MARK)
    assert rec is not None
    forged = body.replace(rec.fields["回答の抜粋"], rp._code_span(rp.approval_statement(H, "c1", REPO_SCOPE, "alice") + "\n" + second))
    assert forged != body
    assert _trusted([_comment(forged)], H, "c1", REPO_SCOPE, _admins("alice")) is None


def test_chat_permission_hashes_the_original_it_was_given():
    """原文のハッシュは、渡した原文から作る。呼び手が別に計算した値を書くのではない（r9-1）。"""
    original = "\n" + rp.approval_statement(H, "c1", REPO_SCOPE, "alice") + "  "
    rec = rp.parse_ruleset_record(rp.render_permission(_given(H, original=original)), rp.PERMISSION_MARK)
    assert rec is not None and rec.fields["原文のハッシュ"] == hashlib.sha256(original.encode()).hexdigest()
    assert _trusted([_comment(rp.render_permission(_given(H, original=original)))], H, "c1", REPO_SCOPE, _admins("alice")) is not None


@pytest.mark.parametrize(
    "original",
    [
        "",
        "はい、許可します",  # 承認の文が無い
        _original("b" * 64),  # 前の提示（違うハッシュ）への回答
        _original(H, change="c0"),  # 前の識別子への回答
        _original(H, scope=ORG_SCOPE),  # 別の対象への回答
        _original(H, by="bob"),  # 別の人の承認の文
        _original("b" * 64) + "\n" + _original(H),  # 前の提示への承認が混ざっている
        # 承認の文を引用して拒否した回答（r1-1・r3-3）
        f"「{rp.approval_statement(H, 'c1', REPO_SCOPE, 'alice')}」とは書きません。許可しません",
        # 承認の文の後に条件を付けた回答
        rp.approval_statement(H, "c1", REPO_SCOPE, "alice") + "。ただし本番の適用は来週にしてください",
        "はい。" + rp.approval_statement(H, "c1", REPO_SCOPE, "alice"),  # 前に別の文がある
    ],
)
def test_chat_permission_refuses_an_original_without_the_current_approval(original):
    """会話の回答の原文に、今の提示への承認の文が無ければ記録を作らない。前の提示への回答をうっかり渡しても許可にならない（r9-1）。"""
    with pytest.raises(ValueError):
        rp.render_permission(_given(H, original=original))


def test_chat_permission_accepts_only_the_approval_statement_up_to_whitespace():
    """承認の文だけの回答は、空白（改行を含む）の違いを除いて一致すれば許可になる（r1-1・r3-3）。"""
    statement = rp.approval_statement(H, "c1", REPO_SCOPE, "alice")
    for original in (statement, f"\n{statement}\n", statement.replace(" ", "\n  ")):
        rec = rp.parse_ruleset_record(rp.render_permission(_given(H, original=original)), rp.PERMISSION_MARK)
        assert rec is not None and rec.lossless("回答の抜粋").split("\n")[0] == statement


@pytest.mark.parametrize("disclose", [True, False])
def test_pinned_workflow_is_shown_only_when_disclosed(disclose):
    """固定先の完全名・パス・SHA は、呼び手が公開してよいと判定したとき（公開・書き先と同じ）だけ載せる。伏せたときは名前のハッシュも
    載せず、伏せたことだけを書く（固定先を含む更新の全体は変更の識別子が縛る。r1-5・r5-1）。"""
    name, path, sha = "acme/secret-ci", "x/ndf-release-queue-check.yml", "f" * 40
    shown = _shown(ORG_SCOPE)._replace(kind="B", workflow_repo=name, workflow_path=path, workflow_sha=sha, disclose_pin=disclose)
    body = rp.render_presentation(shown)
    assert all((secret in body) is disclose for secret in (name, path, sha))
    assert rp.ruleset_digest(name) not in body and rp.ruleset_digest(name.lower()) not in body
    rec = rp.parse_ruleset_record(body, rp.PRESENTATION_MARK)
    assert rec is not None and rp.pin_repo_hidden(rec.lossless(rp.PIN_REPO)) is not disclose
    assert bool(rec.raw(rp.PIN_PATH)) is disclose and bool(rec.raw(rp.PIN_SHA)) is disclose
