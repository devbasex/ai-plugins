"""MVV 判定の前の機械の検査 5 つと、承認ゲートを省けるかの判定（#3295。3364-3・#3017・#2950）。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from ndf.progress import gate, model

SHA = "a" * 64
PASSING = gate.MvvFacts(
    status="approved",
    current=SHA,
    approved=SHA,
    referenced=SHA,
    mode="standard",
    changed=(gate.Changed("src/app.py"),),
    boundary_paths=("infra/**",),
)
FOLLOW = {"verdict": "follow", "reasons": ["Value 1 に従う"], "boundary": [], "exempted": []}


@pytest.mark.parametrize(
    ("check", "changes", "word"),
    [
        (gate.check_mvv_hash, {"status": "unapproved"}, "承認済みでない"),
        (gate.check_mvv_hash, {"current": "b" * 64}, "一致しない"),
        (gate.check_approval_record, {"referenced": None}, "参照が無い"),
        (gate.check_approval_record, {"referenced": "c" * 64}, "一致しない"),
        (gate.check_mode, {"mode": "operation"}, "省かない"),
        (gate.check_mode, {"mode": "documentation"}, "省かない"),
        (gate.check_boundary, {"changed": (gate.Changed("infra/main.tf"),)}, "infra/main.tf"),
        (gate.check_boundary, {"changed": (gate.Changed("src/x.tf", previous="infra/x.tf", renamed=True),)}, "infra/x.tf → src/x.tf"),
        (gate.check_boundary, {"changed": (gate.Changed("src/y.tf", renamed=True),)}, "前のパスが分からない"),
        (gate.check_mvv_decl, {"changed": (gate.Changed(".ndf/mvv.json"),)}, "C7"),
        (gate.check_mvv_decl, {"changed": (gate.Changed("docs/mvv.json", previous=".ndf/mvv.json"),)}, "C7"),
        # 検査 7: 保留の文（理由・本文）は返さず、件数の固定の文だけを返す
        (gate.check_review_holds, {"review_holds": ("見送り X", "本文 Y")}, "レビューの保留が 2 件ある（内容は保留の欄）"),
    ],
)
def test_each_check_refuses_its_own_fact(check, changes, word):
    facts = replace(PASSING, **changes)
    why = check(facts)
    assert why is not None and word in why and "見送り X" not in why
    # すべての検査を通る事実には、省かない理由が無い
    assert check(PASSING) is None and gate.refusals(PASSING) == []
    assert why in gate.refusals(facts)


def test_the_gate_is_skipped_only_for_a_well_formed_follow_without_a_boundary():
    assert gate.may_skip(PASSING, FOLLOW) == (True, [])
    assert gate.may_skip(PASSING, {**FOLLOW, "verdict": "unknown"})[0] is False
    # 明示的に従わない回答も省かない（判断できない unknown とは別のコントラクト）
    assert gate.may_skip(PASSING, {**FOLLOW, "verdict": "not_follow"}) == (False, ["MVV 判定が not_follow"])
    assert gate.may_skip(PASSING, {**FOLLOW, "boundary": ["C4 の削除"]}) == (False, ["レッドラインに当たる: C4 の削除"])
    no_exempted = {k: v for k, v in FOLLOW.items() if k != "exempted"}
    for broken in (
        {"verdict": "follow", "reasons": ["r"], "exempted": []},
        {**FOLLOW, "boundary": [""]},
        {**FOLLOW, "boundary": {}},
        no_exempted,
        {**FOLLOW, "exempted": "C4"},
        "follow",
    ):
        assert gate.may_skip(PASSING, broken) == (False, ["MVV 判定の応答がコントラクトの形でない"])
    # #3017: レッドラインに当たる変更を、boundary が空の「従う」の判定で通さない
    hit = replace(PASSING, changed=(gate.Changed("infra/prod.tf"),))
    skip, why = gate.may_skip(hit, FOLLOW)
    assert skip is False and why == ["レッドラインのパスに当たる: infra/prod.tf"]


def test_the_note_shows_the_boundary_and_why_the_gate_was_not_skipped():
    # #2950: 判定の記録にレッドラインの中身が載り、承認する人が PR から読める
    text = gate.note("design", {**FOLLOW, "boundary": ["C1 の秘密に触れる"]}, ["レッドラインに当たる: C1 の秘密に触れる"])
    assert "### レッドライン\n\n- C1 の秘密に触れる" in text and "### 承認ゲートを省かない理由" in text
    # I-015 の現状固定: 空の箇条書きは「- （無し）」の 1 行。省かない理由が無ければセクションごと載せない
    text = gate.note("design", {"verdict": "follow"}, [])
    assert text == (
        "## MVV 判定（設計 Pull Request のマージ）\n\n- 判定: follow\n\n### 理由\n\n- （無し）\n\n### レッドライン\n\n- （無し）\n"
    )
    assert gate.note("release", None, []).startswith("## MVV 判定（本番系へ届く操作）\n\n- 判定: 無し\n\n### 理由\n\n- （無し）\n")
    # レビューの保留は、あるときだけ載せる
    assert "### レビューの保留\n\n- PR #5: 直っていないレッドライン" in gate.checks.note(
        "design", FOLLOW, [], ["PR #5: 直っていないレッドライン"]
    )


# --- #3959 Task 4: 検査 1 だけが判定を止め、区分ごとの検査が省略だけを止める ---


def test_only_the_first_check_stops_the_verdict():
    assert gate.checks.judgeable(PASSING) is None
    assert "承認済みでない" in str(gate.checks.judgeable(replace(PASSING, status="mismatch", current=None, approved=None)))
    # 検査 2 が外れても判定は打てる（省くかだけが止まる）
    assert gate.checks.judgeable(replace(PASSING, referenced=None)) is None


@pytest.mark.parametrize("kind", ["design", "release"])
def test_each_gate_has_the_checks_in_order(kind):
    assert gate.checks.CHECKS_BY_GATE[kind] == gate.checks.CHECKS and gate.checks.CHECKS[0] is gate.checks.check_mvv_hash
    hit = replace(PASSING, referenced=None)
    assert gate.refusals(hit, kind) == ["スプリントの状態に承認済み MVV の参照が無い"]
    assert gate.may_skip(hit, FOLLOW, kind) == (False, ["スプリントの状態に承認済み MVV の参照が無い"])


# --- #5037: 当たらない判定 ---------------------------------------------------------------------------------------

BASIS = gate.checks.ExemptBasis("c" * 40, (gate.checks.ExemptEnv("dev", 2, True), gate.checks.ExemptEnv("old", 1, False)))
KEPT = {"item": "C4", "environment": 0, "target": 1, "operation": "delete", "matched_by": "host", "restore": "rerun", "matched": True}
UNMATCHED = {"item": "C3", "matched": False}


def test_a_matched_exemption_skips_and_the_boundary_still_keeps_the_gate():
    facts = replace(PASSING, exempt_basis=BASIS)
    assert gate.may_skip(facts, {**FOLLOW, "exempted": [KEPT]}) == (True, [])
    # 条件 13: 範囲に当たる操作が boundary にあれば、当たらない判定があっても省かない
    held = {**FOLLOW, "exempted": [KEPT], "boundary": ["C2: 認可"]}
    assert gate.may_skip(facts, held) == (False, ["レッドラインに当たる: C2: 認可"])


@pytest.mark.parametrize(
    ("basis", "rows", "told"),
    [
        (BASIS, [KEPT, UNMATCHED, {"item": "", "matched": False}], "2 件（C3）"),
        (None, [KEPT], "1 件（C4）"),
        (BASIS, [{"item": "zz-secret", "matched": False}], "1 件"),
        # 再利用した記録の番号が今の定義で有効でない・範囲の外
        (BASIS, [{**KEPT, "environment": 1, "target": 0}], "1 件（C4）"),
        (BASIS, [{**KEPT, "target": 2}], "1 件（C4）"),
        (BASIS, [{**KEPT, "environment": 2}], "1 件（C4）"),
        (BASIS, [{**KEPT, "environment": "dev"}], "1 件（C4）"),
        (BASIS, ["C4"], "1 件"),
    ],
)
def test_an_exemption_that_does_not_fit_the_definition_keeps_the_gate(basis, rows, told):
    facts = replace(PASSING, exempt_basis=basis)
    assert gate.may_skip(facts, {**FOLLOW, "exempted": rows}) == (False, [f"当たらない判定が定義に合わない: {told}"])


def test_the_note_lists_the_exemptions_with_the_commit_of_the_definition():
    def note(*rows, commit="c" * 40):
        view = model.exempt_view({**FOLLOW, "exempted": list(rows), "exempted_commit": commit})
        return gate.note("design", FOLLOW, [], exempted=model.exempt_lines(view, "o/r"))

    text = note(KEPT, UNMATCHED)
    assert "### 当たらない判定" in text and "当たらない判定: C4・環境 0・対象 1・`delete`・`host`・`rerun`" in text
    assert f"https://github.com/o/r/blob/{'c' * 40}/.ndf/environments.json" in text and "当たらない判定（C3）: 定義に合わない" in text
    assert note() == gate.note("design", FOLLOW, [])
    # 定義を読めなかったときはコミットが無いので、開けないリンクを書かない
    unread = note(UNMATCHED, commit="")
    assert "https://" not in unread and "定義を読めない" in unread
