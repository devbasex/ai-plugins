"""ルールセット変更の許可の記録（`ndf.core.ruleset_permission`）のテスト。

許可の記録が無い・識別子が違う・提示のハッシュが違う・書いた人が管理者でない・編集された、のどれでも信用しない（#5099 の受け入れ条件 4）。
"""

from __future__ import annotations

import pytest

from ndf.core import ruleset_permission as rp

REPO_SCOPE = rp.Scope(repo="o/r", org=None, ruleset_id=7)
ORG_SCOPE = rp.Scope(repo="o/r", org="acme", ruleset_id=9)
CURRENT = [{"type": "merge_queue", "parameters": {"grouping_strategy": "HEADGREEN"}}]
ADDED = [{"type": "merge_queue", "parameters": {"grouping_strategy": "ALLGREEN"}}]


def _shown(scope=REPO_SCOPE, change="c1"):
    return rp.Shown(scope=scope, change=change, kind="A", added=ADDED, impact="o/r の main だけ", base="main")


def _given(shown_hash, scope=REPO_SCOPE, change="c1", route="chat", **kw):
    fields = {"by": "alice", "quote": "許可します（2026-12-02 10:00）"}
    if route != "chat":
        fields = {"by": "alice", "evidence": "https://github.com/o/r/pull/1#issuecomment-1"}
    fields.update(kw)
    return rp.Given(shown_hash=shown_hash, change=change, scope=scope, route=route, **fields)


def _comment(body, cid=1, author="alice", author_id=10, edited=None, created_edit=False):
    return rp.CommentEdit(cid, author, author_id, body, f"https://x/{cid}", edited, created_edit)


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
    base = rp.change_id(REPO_SCOPE, CURRENT, ADDED)
    assert len(base) == 16
    assert base == rp.change_id(REPO_SCOPE, tuple(CURRENT), tuple(ADDED))
    assert base != rp.change_id(rp.Scope("o/r", None, 8), CURRENT, ADDED)  # ID
    assert base != rp.change_id(rp.Scope("o/r", "acme", 7), CURRENT, ADDED)  # 組織名
    assert base != rp.change_id(REPO_SCOPE, [*CURRENT, {"type": "x"}], ADDED)  # 今の規則が変わった
    assert base != rp.change_id(REPO_SCOPE, CURRENT, [{"type": "y"}])  # 足す規則が違う


def test_change_id_of_org_ruleset_ignores_target_repo():
    a = rp.change_id(rp.Scope("o/r1", "acme", 9), CURRENT, ADDED)
    assert a == rp.change_id(rp.Scope("o/r2", "acme", 9), CURRENT, ADDED)
    assert a != rp.change_id(rp.Scope("o/r1", "other", 9), CURRENT, ADDED)


def test_presentation_roundtrip():
    shown = _shown(ORG_SCOPE)._replace(workflow_repo="acme/ci", workflow_path="x/ndf-release-queue-check.yml", workflow_sha="abc")
    body = rp.render_presentation(shown)
    rec = rp.parse_ruleset_record(body, rp.PRESENTATION_MARK)
    assert rec is not None
    assert rec.fields["変更"] == "c1"
    assert rp.record_scope(rec) == ORG_SCOPE
    assert rec.fields["固定先の SHA"] == "abc"
    assert rp.presentation_hash(body) != rp.presentation_hash(body + " ")


def test_parse_record_rejects_wrong_marker_missing_field_and_non_leading_marker():
    body = rp.render_presentation(_shown())
    assert rp.parse_ruleset_record(body, rp.PERMISSION_MARK) is None
    assert rp.parse_ruleset_record(body.replace("変更: c1\n", ""), rp.PRESENTATION_MARK) is None
    assert rp.parse_ruleset_record("手で書いた\n" + body, rp.PRESENTATION_MARK) is None
    assert rp.parse_ruleset_record("", rp.PRESENTATION_MARK) is None


def test_values_cannot_inject_lines():
    """回答の原文が改行で別の欄を偽造しても、欄は書いた値のまま。"""
    shown_hash = "h" * 64
    given = _given(shown_hash, quote="はい\n識別子: evil\n提示のハッシュ: other")
    rec = rp.parse_ruleset_record(rp.render_permission(given), rp.PERMISSION_MARK)
    assert rec is not None
    assert rec.fields["識別子"] == "c1" and rec.fields["提示のハッシュ"] == shown_hash
    assert "evil" in rec.fields["回答の原文"]


@pytest.mark.parametrize("route", rp.ROUTES)
def test_trusted_permission_accepts_every_route(route):
    h = "a" * 64
    c = _comment(rp.render_permission(_given(h, route=route)))
    got = rp.trusted_permission([c], h, "c1", REPO_SCOPE, _admins("alice"))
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
    got = rp.trusted_permission(comments, h, "c1", REPO_SCOPE, is_admin)
    assert got is not None and got.comment_id == 3 and asked == ["bob", "alice"]
    asked.clear()
    got = rp.trusted_permission([_comment(body, cid=i) for i in (5, 9, 2)], h, "c1", REPO_SCOPE, lambda a: asked.append(a) or True)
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
            body = rp.render_permission(_given(H, quote=""))
        elif case == "chat_with_evidence":
            body = rp.render_permission(_given(H, evidence="https://x/e"))
        comments = [_comment(body, **kw)]
    assert rp.trusted_permission(comments, shown_hash, change, scope, admins) is None


def test_trusted_permission_org_scope_requires_matching_org():
    given = _given(H, scope=ORG_SCOPE)
    c = _comment(rp.render_permission(given))
    assert rp.trusted_permission([c], H, "c1", ORG_SCOPE, _admins("alice")) is not None
    assert rp.trusted_permission([c], H, "c1", rp.Scope("o/r", "other", 9), _admins("alice")) is None
    assert rp.trusted_permission([c], H, "c1", REPO_SCOPE, _admins("alice")) is None


def test_admin_is_judged_by_comment_author_not_by_body():
    given = _given(H, by="mallory")
    c = _comment(rp.render_permission(given), author="mallory")
    seen = []
    assert rp.trusted_permission([c], H, "c1", REPO_SCOPE, lambda login: seen.append(login) or False) is None
    assert seen == ["mallory"]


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
    inline = rp.render_ruleset_intent(_intent(before_json='{"a": 1}'))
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


def test_lossless_fields_restore_path_spaces_and_multiline_quote():
    shown = _shown()._replace(workflow_repo="a/b", workflow_path="x  y/z.yml", workflow_sha="s")
    rec = rp.parse_ruleset_record(rp.render_presentation(shown), rp.PRESENTATION_MARK)
    assert rec is not None and rec.lossless("固定先のパス") == "x  y/z.yml"
    quote = "はい\n  ただし main だけ"
    rec = rp.parse_ruleset_record(rp.render_permission(_given("h" * 64, quote=quote)), rp.PERMISSION_MARK)
    assert rec is not None and rec.lossless("回答の原文") == quote


def test_unicode_line_separators_roundtrip():
    quote = "はい\u2028続き\x85さらに\u2029末尾"
    rec = rp.parse_ruleset_record(rp.render_permission(_given("h" * 64, quote=quote)), rp.PERMISSION_MARK)
    assert rec is not None and rec.lossless("回答の原文") == quote


def test_chat_permission_with_truncated_quote_is_not_trusted():
    h = "a" * 64
    body = rp.render_permission(_given(h)).replace('）"', "）")
    assert rp.trusted_permission([_comment(body)], h, "c1", REPO_SCOPE, _admins("alice")) is None


def test_record_scope_skips_ruleset_id_beyond_int_digit_limit():
    rec = rp.Record({"リポジトリ": "o/r", "組織": "-", "ルールセット": "9" * 5000})
    assert rp.record_scope(rec) is None


def test_chat_permission_with_deeply_nested_quote_is_skipped_not_raised():
    h = "a" * 64
    body = rp.render_permission(_given(h)).replace(rp.render_permission(_given(h)).splitlines()[-1], "回答の原文: " + "[" * 100000)
    assert rp.trusted_permission([_comment(body)], h, "c1", REPO_SCOPE, _admins("alice")) is None
