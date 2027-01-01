"""計画に入れる前に、ほかの人が書いた内容のある Issue を確かめと本人の承認へ回す（`admission`。#7597）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters.github import GitHubError
from ndf.domains.ask import files
from ndf.domains.queue import admission_world, authors, check_notes, history, shape
from ndf.domains.queue.scope import OUTSIDE_WHY, SCOPE
from ndf.domains.run import issue_trail
from ndf.domains.run.issue_check import Conclusion

from ._admission_case import BODY, BOT, DANGER, GUEST, MATE, ME, Case, finding

CHECK, APPROVAL = authors.WAITS_CHECK, authors.WAITS_APPROVAL
MORE = BODY + "\n並べ替えも足す"


def _within(case: Case) -> None:
    case.found = lambda _subject: finding(Conclusion.WITHIN_SCOPE)


# --- 流れるものと待つもの ---


def test_本人が作成した_Issue_は_確かめも承認も無しに始まる(case: Case) -> None:
    case.issues.put(1, ME)
    assert case.pick(1) == [] and case.cycle() == [1]
    assert case.checked == [] and case.questions() == [] and case.waits() == {}


@pytest.mark.parametrize("by", [GUEST, BOT])
def test_他人とほかの_bot_が作成した_Issue_は_書き込み権限があっても_確かめと承認の前に始まらない(case: Case, by: int) -> None:
    case.issues.put(1, by)
    case.pick(1)
    assert case.cycle() == [] and case.waits() == {1: APPROVAL} and case.entry["queue"] == []
    assert len(case.checked) == 1 and len(case.questions()) == 1
    case.reply("承認する")
    assert case.cycle() == [1] and case.waits() == {} and len(case.checked) == 1


def test_メンバーが作成した_Issue_は_確かめが済むまで始まらず_範囲の中なら承認なしで証跡を残して始まる(case: Case) -> None:
    case.issues.put(1, MATE)
    case.entry["queue"] = [1]  # 守りを入れる前に、判断がキューへ入れていた
    case.found = case.fail
    assert case.cycle() == [] and case.waits() == {1: CHECK}
    case.issues.put(2, MATE)
    _within(case)
    case.pick(2)
    assert case.cycle() == [2] and case.questions() == []
    (trail,) = case.issues.trails(2)
    assert trail.kind == "adopted" and {a.by for a in trail.adopted} == {MATE}


@pytest.mark.parametrize("found", [finding(Conclusion.ASK_PERSON), DANGER])
def test_メンバーの文でも_決めきれないか危険なら_閉じずに質問を_1_件だけ出して承認を待つ(case: Case, found: object) -> None:
    case.issues.put(1, MATE)
    case.found = lambda _subject: found  # type: ignore[assignment,return-value]
    case.pick(1)
    for _ in range(3):
        assert case.cycle() == [] and case.waits() == {1: APPROVAL}
    assert len(case.questions()) == 1 and case.issues.closed == set() and len(case.checked) == 1


def test_ほかの計画が受け持つ_Issue_は_承認を頼まず_受け持てた周に頼む(case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    case.issues.put(1, MATE)
    monkeypatch.setattr(admission_world, "not_owned_reason", lambda _main, number: "pc-b の計画が受け持っている")
    case.pick(1)
    assert case.cycle() == [] and case.questions() == []
    monkeypatch.setattr(admission_world, "not_owned_reason", lambda _main, number: None)
    assert case.cycle() == [] and len(case.questions()) == 1 and len(case.checked) == 1


def test_確かめるのは_本人が担当者のものと選ばれたものだけで_ほかの開いた_Issue_では_AI_を起動しない(case: Case) -> None:
    case.issues.put(1, GUEST, is_mine=True)
    for number in (2, 3, 4):
        case.issues.put(number, GUEST)
    for _ in range(3):
        assert case.cycle() == []
    assert len(case.checked) == 1 and case.waits() == {1: APPROVAL, 2: CHECK, 3: CHECK, 4: CHECK}
    case.pick(3)
    assert len(case.checked) == 2 and case.waits()[3] == APPROVAL and case.waits()[2] == CHECK


def test_周が確かめの_AI_を起動するのは_1_件ずつ(case: Case) -> None:
    for number in (1, 2, 3):
        case.issues.put(number, GUEST, is_mine=True)
    for launched in (1, 2, 3, 3):
        case.cycle()
        assert len(case.checked) == launched


def test_中断の間は_確かめの_AI_を起動しない(case: Case) -> None:
    case.issues.put(1, GUEST, is_mine=True)
    case.cycle({"at": 0, "until": None})
    assert case.checked == [] and case.waits() == {1: CHECK}


def test_絞りと検証の両方を満たす_Issue_だけが始まる(case: Case) -> None:
    case.issues.put(1, ME)
    case.issues.put(2, GUEST)
    case.issues.put(3, ME)
    case.entry[SCOPE] = {"kind": "label", "name": "now"}
    case.inside = authors.Inside([1, 2], {authors.OTHER_SCOPE: [3]})
    case.cycle()
    errors = case.pick(1, 2, 3)
    assert case.cycle() == [1] and any("#3" in e for e in errors)
    assert case.entry[OUTSIDE_WHY] == {authors.OTHER_SCOPE: [3], APPROVAL: [2]}
    case.reply("承認する")
    assert set(case.cycle()) == {1, 2}


# --- 承認と却下 ---


def test_承認でキューへ入り_却下なら入らず_聞き直さない(case: Case) -> None:
    case.issues.put(1, GUEST)
    case.pick(1)
    case.reply("却下する")
    for _ in range(3):
        assert case.cycle() == []
    assert case.waits() == {1: authors.REJECTED} and case.questions() == [] and len(case.checked) == 1


def test_流してよいラベルも_ほかの人の証跡も_編集された証跡も_承認の代わりにならない(case: Case) -> None:
    case.issues.put(1, GUEST)
    case.pick(1)
    case.reply("承認する")
    approved = case.issues.comments[1][0].text
    case.issues.put(2, GUEST)
    case.issues.labels[2] = ["ndf: go"]
    case.issues.put(3, GUEST)
    case.issues.comment(3, approved.replace("#1", "#3"), by=GUEST)
    case.issues.put(4, GUEST)
    case.issues.comment(4, approved.replace("#1", "#4"), editors=(GUEST,))
    case.pick(2, 3, 4)
    for _ in range(3):
        assert set(case.cycle()) <= {1}
    assert set(case.waits()) == {2, 3, 4}


@pytest.mark.parametrize("by_person", [True, False])
def test_番号を挙げた頼みでも_確かめと承認の前に始まらず_断った理由が残る(case: Case, by_person: bool) -> None:
    case.issues.put(1, GUEST)
    errors = case.pick(wish="#1 を流して", by_person=by_person)
    assert case.cycle() == [] and case.waits() == {1: APPROVAL} and len(case.questions()) == 1
    assert any("#1" in e and "承認" in e for e in errors)
    case.reply("承認する")
    assert case.cycle() == [1]


# --- 危険な Issue ---


def test_他人が作成した明らかに危険な_Issue_は_理由を付けて閉じ_計画に入らない(case: Case) -> None:
    case.issues.put(1, GUEST)
    case.found = lambda _subject: DANGER
    case.pick(1)
    assert case.issues.closed == {1} and len(case.issues.comments[1]) == 1
    for _ in range(3):
        assert case.cycle() == []
    assert case.waits() == {} and case.entry["queue"] == [] and case.questions() == []


def test_危険として閉じた_Issue_を開き直すと_閉じ直さずに質問を_1_件出す(case: Case) -> None:
    case.issues.put(1, GUEST)
    case.found = lambda _subject: DANGER
    case.pick(1)
    case.cycle()
    case.issues.closed.clear()
    for _ in range(3):
        assert case.cycle() == []
    assert case.issues.closed == set() and len(case.questions()) == 1 and len(case.checked) == 1
    case.reply("承認する")
    assert case.cycle() == [1]


def test_危険な_Issue_を閉じる権限が無ければ_コメントを付けずに_本人へ_1_回だけ知らせる(case: Case) -> None:
    case.issues.put(1, GUEST)
    case.found = lambda _subject: DANGER
    case.issues.close_error = GitHubError("403")
    case.pick(1)
    for _ in range(3):
        assert case.cycle() == []
    assert case.issues.closed == set() and case.issues.comments[1] == [] and len(case.told) == 1 and 1 in case.waits()


def test_本人の_Issue_が危険に書き換えられたら_閉じずに本人へ知らせ_危険な頼みが消えれば始まる(case: Case) -> None:
    case.issues.put(1, ME)
    case.issues.rewrite(1, GUEST, MORE)
    case.found = lambda _subject: DANGER
    case.pick(1)
    for _ in range(3):
        assert case.cycle() == []
    assert case.issues.closed == set() and len(case.told) == 1 and 1 in case.waits()
    case.issues.rewrite(1, ME, BODY)
    assert case.cycle() == [1]


# --- 書き換え ---


def test_本人の_Issue_をメンバーが範囲の中で書き換えたら_確かめてから取り入れて始まる(case: Case) -> None:
    case.issues.put(1, ME)
    case.issues.rewrite(1, MATE, MORE)
    case.entry["queue"] = [1]
    _within(case)
    assert case.cycle() == [1] and len(case.checked) == 1
    assert [t.kind for t in case.issues.trails(1)] == ["adopted"]


def test_本人の_Issue_を他人が頼む内容まで書き換えたら_承認まで始まらない(case: Case) -> None:
    case.issues.put(1, ME)
    case.pick(1)
    case.issues.rewrite(1, GUEST, MORE)  # キューに入った後の書き換え
    assert case.cycle() == [] and case.waits() == {1: APPROVAL}
    case.reply("承認する")
    assert case.cycle() == [1]


def test_頼む内容が同じ書き換えは_承認なしで始まり_確かめ直さない(case: Case) -> None:
    case.issues.put(1, ME)
    case.issues.rewrite(1, GUEST, "しぼりこみを足す")
    case.found = lambda _subject: finding(Conclusion.SAME_MEANING)
    case.pick(1)
    for _ in range(3):
        assert case.cycle() == [1]
    assert len(case.checked) == 1 and case.questions() == [] and case.waits() == {}


def test_チェックと空白だけの書き換えでは_AI_も起動せずに始まる(case: Case) -> None:
    case.issues.put(1, ME, "- [ ] 絞り込みを足す")
    case.issues.rewrite(1, GUEST, "- [x] 絞り込みを足す  \n")
    case.pick(1)
    assert case.cycle() == [1] and case.checked == []


def test_書き換えで確かめの_AI_を起動するのは_24_時間に_3_回まで(case: Case) -> None:
    case.issues.put(1, ME)
    case.pick(1)
    for n in range(6):
        case.issues.rewrite(1, GUEST, f"{MORE} {n}")
        assert case.cycle() == []
    assert len(case.checked) == 3 and case.waits() == {1: CHECK}


# --- 確かめの失敗 ---


def _later(case: Case, days: int) -> None:
    """前の失敗から `days` 日が過ぎたことにする。"""
    kept = check_notes.read_checks(case.folder, 1)
    kept[admission_world.FAILED]["at"] = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    check_notes.write_checks(case.folder, 1, kept)


def test_確かめの失敗は_3_回まで試し_続けば見立ての無い質問を出さずに_理由を本人へ_1_回知らせて待つ(
    case: Case,
) -> None:
    case.issues.put(1, GUEST)
    case.found = case.fail
    case.pick(1)
    assert len(case.checked) == 1
    case.cycle()
    assert len(case.checked) == 1  # 間隔を空けるまで試さない
    for _ in range(5):
        _later(case, 1)
        assert case.cycle() == []
    assert len(case.checked) == 3 and case.questions() == [] and case.issues.closed == set()
    assert len(case.told) == 1 and "3 回続けて失敗" in case.told[0] and case.waits() == {1: CHECK}
    case.found = lambda _subject: finding(Conclusion.ASK_PERSON)
    case.pick(wish="#1 を流して")  # 本人が番号を挙げれば、もう一度試す
    assert len(case.checked) == 4 and case.waits() == {1: APPROVAL}


def test_管理先から履歴を読めない_Issue_は_本人が作成していても始まらず_読めたら始まる(case: Case) -> None:
    case.issues.put(1, ME)
    case.issues.read_error = GitHubError("404")
    case.entry["queue"] = [1]
    assert case.cycle() == [] and case.waits() == {1: CHECK} and case.checked == []
    case.issues.read_error = None
    assert case.cycle() == [1]


def test_判断が選んだ_Issue_を読めなくても_判断の結果は写す(case: Case, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    def fail(_main: str, _numbers: Any = None) -> Any:
        raise GitHubError("届かない")

    case.issues.put(1, GUEST)
    monkeypatch.setattr(case, "issue_contents", fail)
    case.pick(1)
    assert (case.entry["queue"], case.checked) == ([1], [])
    assert "判断が選んだ Issue を照らせない: GitHubError: 届かない" in capsys.readouterr().err


def test_判断が選んだ_Issue_は_待っている行に_選ばれたことを足して残す(case: Case) -> None:
    for number in (1, 2, 3):
        case.issues.put(number, GUEST)
    case.cycle()

    def chosen() -> list[tuple[int, bool]]:
        return [(row["issue"], row[shape.CHOSEN]) for row in case.entry[shape.ADMISSION]]

    assert chosen() == [(1, False), (2, False), (3, False)]
    case.pick(1)
    case.entry[shape.ADMISSION] = [row for row in case.entry[shape.ADMISSION] if row["issue"] != 2]
    case.pick(2)  # 行の無いものは足し、前に選ばれたものは残す。確かめた行は末尾へ移る
    assert chosen() == [(3, False), (1, True), (2, True)]


# --- 開発中に止まったもの ---


def _stop(case: Case) -> None:
    case.issues.put(1, ME)
    case.issues.rewrite(1, GUEST, MORE)
    case.admit_issue(case.main, 1)
    case.stop_in_run(1)
    assert case.cycle() == []
    assert [row["issue"] for row in case.entry[shape.UNAPPROVED]] == [1] and len(case.questions()) == 1


def test_開発中に止まった_Issue_は_承認すると止まった所から続く(case: Case) -> None:
    _stop(case)
    case.reply("承認する")
    assert case.cycle() == [1]
    assert (case.entry["running"], case.entry[shape.AGAIN], case.entry[shape.UNAPPROVED]) == ([1], [1], [])


def test_開発中に止まった_Issue_は_頼む内容を戻しても止まった所から続く(case: Case) -> None:
    _stop(case)
    for _ in range(2):
        assert case.cycle() == []
    case.issues.rewrite(1, ME, BODY)
    assert case.cycle() == [1] and case.entry[shape.AGAIN] == [1]


def test_コメントの承認を待って止まった_Issue_は_題と本文が流してよくても続けない(case: Case) -> None:
    case.issues.put(1, ME)
    case.stop_in_run(1, is_content=False)
    for _ in range(3):
        assert case.cycle() == []
    assert [row["issue"] for row in case.entry[shape.UNAPPROVED]] == [1]


# --- 記録 ---


def test_確かめの_AI_の使用量は計画の履歴に残る(case: Case) -> None:
    case.issues.put(1, GUEST)
    case.pick(1)
    (row,) = [
        r
        for r in history.read(admission_world.queue_watch.queue_folder(), datetime.now(UTC) - timedelta(days=1))
        if r["kind"] == history.ISSUE_CHECK
    ]
    assert (row["repo"], row["name"]) == (case.main, "#1")


def test_守りが_Off_なら_どの_Issue_も待たせない(case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admission_world.issue_gate, "is_on", lambda _main: False)
    case.issues.put(1, GUEST)
    case.pick(1)
    assert case.cycle() == [1] and case.checked == [] and case.waits() == {}


def test_承認の証跡は_本人が書いた形で残る(case: Case) -> None:
    case.issues.put(1, GUEST)
    case.pick(1)
    case.reply("承認する")
    (trail,) = case.issues.trails(1)
    assert (trail.kind, trail.by, trail.content) == ("approved", ME, issue_trail.content_digest("題 1", BODY))
    assert len(case.questions(files.ANSWERED)) == 1 and Path(case.main).is_dir()
