"""ほかの人が書いた Issue のコメントを確かめ、開発する AI へ渡すものを選ぶ（#7682）。`issue_gate.Gate` が、AI への指示を作るたびに呼ぶ。

| コメント | 扱い |
| --- | --- |
| 本人だけが書いて編集した | 確かめずに渡す |
| 有効な証跡で、本人が渡すと決めたか、取り入れた | 渡す。文が変われば証跡と合わなくなり、確かめる前に戻る |
| 本人が渡さないと決めた | 渡さず、同じ文では聞き直さない |
| 編集した人が分からない | 本人のものも渡さない |
| ほか | 確かめの AI（`issue_check.check_comments`）で見分ける。メンバーの範囲の中のものは証跡を書いて取り入れる。頼みの無いものと他人の明らかに危険なものは渡さず、残りは本人へ聞く |

本人への質問は、1 つの Issue に 1 件だけ持つ。回答を待つ間に付いた他人のコメントは、回答の後にまとめて確かめる。
どの失敗でも、渡さずに理由を知らせるだけで、開発は止めない。題と本文の確かめと質問は `issue_admission` が行う。

開発を止めるのは、取り入れて渡したコメントを書いた人が、メンバーの一覧から外れたときだけである（`review_adopted`。#7683）。

| 取り入れて渡したコメント | 扱い |
| --- | --- |
| 本人が渡すと決めた・書いた人が今もメンバー | そのまま続ける |
| 本人が渡さないと決めた | 外して作り直す |
| 書いた人が外れ、同じ文が残っている | 止めて本人へ聞く |
| 書いた人が外れ、消えたか文が変わった | 聞かずに、外して作り直す（承認する文が無い） |
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core.issue_body import is_own_notice
from ndf.domains.ask import brief, files, intake, issue_ask, shape, summary, window
from ndf.domains.run import ai, issue_admission, issue_check, issue_comments, issue_members, issue_trail
from ndf.domains.run.issue_admission import FINDINGS, Desk, as_literal
from ndf.domains.run.issue_check import Conclusion, Finding, Subject
from ndf.domains.run.issue_comments import Handed
from ndf.domains.run.issue_history import Comment
from ndf.domains.run.issue_members import Members, Role
from ndf.domains.run.issue_trail import Adopted, Mark
from ndf.domains.run.spend import Spend
from ndf.domains.run.trackers import FAILURES

# コメントで確かめの AI を起動する回数の上限
CHECKS = "run.issue-comment-checks"
# 覚え（`kept`）の項目: 省いた引用の文。引用の元のコメントが後から消されても、確かめていない文として省き続ける
QUOTED = "quoted"
_UNCHECKED = "まだ確かめていないもの"
_WAITING = "本人が決めるのを待つもの"
_LEFT = {
    Conclusion.NO_REQUEST: "頼みの無いもの",
    Conclusion.WITHIN_SCOPE: "取り入れた証跡を書けていないもの",
    Conclusion.ASK_PERSON: _WAITING,
    Conclusion.DANGEROUS: "明らかに危険なもの",
}


class Admitted(NamedTuple):
    """`handed` は AI へ渡す章と知らせ、`adopted` は本人の承認なしで取り入れて渡したコメントの記録の行、`calls` は確かめの AI の使用量とアカウント。"""

    handed: Handed
    adopted: tuple[dict[str, Any], ...] = ()
    calls: tuple[tuple[Spend, Optional[str]], ...] = ()


class Reviewed(NamedTuple):
    """取り入れて渡したコメントを照らした結果。`dropped` は外して作り直すもの（記録の行）、`waits` は本人の回答を待つか。"""

    dropped: tuple[dict[str, Any], ...] = ()
    waits: bool = False


class _Row(NamedTuple):
    """コメント 1 件と、その識別値・区分・区分を決めた人。編集した人が分からなければ `role` は None。"""

    comment: Comment
    mark: Mark
    role: Optional[Role]
    writer: Optional[int]

    @property
    def key(self) -> str:
        """見立ての覚えのキー。文か区分が変われば、確かめ直す。"""
        return f"{self.role}:{self.mark.content}"

    @property
    def adopted(self) -> Adopted:
        """取り入れた証跡の行。メンバーが書いたコメントだけが使う。"""
        comment, writer = self.comment, self.writer
        assert writer is not None
        login = comment.name if comment.by == writer else f"利用者 ID {writer}"
        return Adopted(issue_trail.COMMENT, self.mark.content, writer, login, comment.at)


@dataclass
class _Case:
    """進めている Issue。`base` は基準の内容、`choices` は本人の決定、`adopted` は取り入れたコメント、`question` は終わっていない質問、
    `faults` は知らせる失敗。"""

    number: int
    base: tuple[str, str]
    kept: MutableMapping[str, Any]
    rows: list[_Row]
    choices: dict[Mark, bool]
    adopted: set[Mark]
    question: Optional[dict[str, Any]]
    members: Members
    faults: list[str] = field(default_factory=list)

    def is_given(self, row: _Row) -> bool:
        if row.role is None:
            return False
        return row.role is Role.ME or (self.choices[row.mark] if row.mark in self.choices else row.mark in self.adopted)

    def pending(self) -> list[_Row]:
        """本人の決定も取り入れた証跡も無い、ほかの人のコメント。"""
        return [r for r in self.rows if r.role is not None and r.mark not in self.choices and not self.is_given(r)]

    def finding(self, row: _Row) -> Optional[Finding]:
        found = self.kept[FINDINGS].get(row.key)
        return None if found is None else issue_admission.finding_from(found)

    def withheld(self, but: Optional[_Row] = None) -> list[str]:
        """渡していないコメントの文（`but` を除く）と、前に省いた引用。"""
        left = [r.comment for r in self.rows if r is not but and not self.is_given(r)]
        return [*issue_comments.withheld_words(left), *self.kept[QUOTED]]


def admit_comments(desk: Desk, number: int, base: tuple[str, str], kept: MutableMapping[str, Any]) -> Admitted:
    """Issue `number` のコメントから、開発する AI へ渡すものを選ぶ。まだ確かめていないものは、確かめ・取り入れる・質問を行う。

    `kept` は呼び手が Issue ごとに残す覚え（JSON にできる値だけ）で、確かめを重ねないために読み書きする。渡してよい根拠にはしない。"""
    desk.calls = []
    faults: list[str] = []
    try:
        _write_answers(desk, number)
    except FAILURES as exc:
        faults.append(f"コメントの質問への回答の証跡を書けないので、次にやり直す: {exc}")
    try:
        case = _read_case(desk, number, base, kept)
    except FAILURES as exc:
        return Admitted(issue_comments.without_comments(str(exc)))
    case.faults += faults
    try:
        for is_member in (True, False):
            _check_new(desk, case, is_member)
        _adopt_members(desk, case)
        _ask_person(desk, case)
    except FAILURES as exc:
        case.faults.append(f"Issue のコメントの確かめか、証跡か質問を書くことに失敗したので、渡さずに続ける: {exc}")
    return _given_to_ai(desk, case)


def _write_answers(desk: Desk, number: int) -> None:
    """前に書けなかった、コメントの質問への回答の証跡を書く。"""
    for question in issue_admission.unwritten_answers(desk.main, number, issue_ask.COMMENTS):
        issue_admission.write_answer_trail(desk.issues, desk.main, question)


def review_adopted(
    desk: Desk, number: int, base: tuple[str, str], kept: MutableMapping[str, Any], used: Sequence[dict[str, Any]]
) -> Reviewed:
    """取り入れて AI へ渡したコメント `used`（記録の行）を、本人の決定と今のメンバーの一覧に照らし、必要なら質問を 1 件出す。
    確かめの AI は起動しない。管理先を読み書きできなければ例外で、呼び手が止まる。"""
    _write_answers(desk, number)
    case = _read_case(desk, number, base, kept)
    now = {r.mark: r for r in case.rows if r.role is not None}
    dropped, lost = [], []
    for row in used:
        mark = Mark(row["comment"], row["content"])
        if mark in case.choices:
            if not case.choices[mark]:
                dropped.append(row)
        elif case.members.role(row["by"]["id"]) is Role.OUTSIDER:
            if mark in now:
                lost.append(now[mark])
            else:
                dropped.append(row)
    if lost:
        _ask_about_lost(desk, case, lost)
    return Reviewed(tuple(dropped), bool(lost))


def _ask_about_lost(desk: Desk, case: _Case, lost: Sequence[_Row]) -> None:
    """一覧から外れた人の、取り入れたコメントを使い続けてよいかを聞く。ほかのコメントの質問が待っていれば取り下げる（質問は 1 件だけにする）。"""
    if case.question is not None:
        if {r.mark for r in lost} <= set(_asked_marks(case.question)):
            return
        withdraw_question(desk.main, case.number, "取り入れたコメントを書いた人がメンバーの一覧から外れたので、先にそのコメントを聞く")
    why = case.members.fault or "取り入れた後に、書いた人がチームのメンバーの一覧から外れた"
    found = Finding(Conclusion.WITHIN_SCOPE, (), (), "取り入れて開発に使ったコメント（全文は根拠にある）", "取り入れたときの見立て", (why,))
    question = _comments_question(desk, case, [(r, found) for r in lost], stops=True)
    window.put_question(question, desk.main, desk.main, intake=intake.entry(os.environ, None, gate=True))


def count_withheld(desk: Desk, number: int, base: tuple[str, str], kept: MutableMapping[str, Any]) -> str:
    """AI へ渡していないコメントの、呼び名ごとの件数（無ければ空）。確かめも質問もしない。文は載せない。"""
    return _given_to_ai(desk, _read_case(desk, number, base, kept)).handed.left


def _read_case(desk: Desk, number: int, base: tuple[str, str], kept: MutableMapping[str, Any]) -> _Case:
    issues = desk.issues
    me = issues.my_id()
    if me is None:
        raise OSError("本人（NDF が使う管理先の利用者）が分からない")
    comments = issues.written_comments(number)
    members = issue_members.read_members(me, issues.trust_source() is not None, desk.clock())
    name = issue_trail.trail_issue(issues.repo, issues.ref(number))
    rows = [r for c in comments if not ((r := _row_of(c, members)).role in (Role.ME, None) and is_own_notice(c.text))]
    kept_by_trail = issue_trail.adopted(comments, members, name)
    adopted = {
        r.mark for r in rows if r.role is Role.MEMBER and (issue_trail.COMMENT, r.mark.content, r.writer, r.comment.at) in kept_by_trail
    }
    old = kept[FINDINGS] if FINDINGS in kept else {}
    kept[FINDINGS] = {r.key: old[r.key] for r in rows if r.key in old}
    kept.setdefault(QUOTED, [])
    case = _Case(number, base, kept, rows, issue_trail.comment_choices(comments, me, name), adopted, None, members)
    case.question = _unsettled_question(desk.main, case)
    return case


def _row_of(comment: Comment, members: Members) -> _Row:
    """書いた人と編集した人から決めた区分。本人のほかに 2 人以上が書いていれば、他人のものとする。"""
    mark = issue_admission.comment_mark(comment)
    others = {comment.by, *comment.editors} - {members.me}
    # Redmine は最後に編集した人だけを返す。本人だけが見えていても、書いたときの文が無ければ、途中で編集した人を言い切れない
    if None in comment.editors or (not others and comment.editors and comment.first is None):
        return _Row(comment, mark, None, None)
    if len(others) > 1:
        return _Row(comment, mark, Role.OUTSIDER, None)
    writer = next(iter(others), members.me)
    return _Row(comment, mark, members.role(writer), writer)


def _asked_marks(question: dict[str, Any]) -> list[Mark]:
    return [Mark(row["id"], row["content"]) for row in question[issue_ask.COMMENTS][issue_ask.ROWS]]


def _unsettled_question(main: Path, case: _Case) -> Optional[dict[str, Any]]:
    """回答を待つか、回答の証跡をまだ書けていない質問。載せたコメントがどれも変わったか消えていれば、取り下げる。"""
    unwritten = issue_admission.unwritten_answers(main, case.number, issue_ask.COMMENTS)
    waiting = [q for q in issue_admission.questions_of(main, case.number, issue_ask.COMMENTS) if q["state"] == files.WAITING]
    left = {r.mark for r in case.pending()}
    if waiting and left.isdisjoint(_asked_marks(waiting[0])):
        withdraw_question(main, case.number, "載せたコメントがどれも変わったか消えたので、この質問は使わない")
        waiting = []
    return next(iter([*unwritten, *waiting]), None)


def withdraw_question(main: Path, number: int, why: str) -> None:
    """Issue `number` の、回答を待つコメントの質問を取り下げる。"""
    issue_admission.withdraw_questions(main, number, issue_ask.COMMENTS, why)


# --- 確かめ ---


def _check_new(desk: Desk, case: _Case, is_member: bool) -> None:
    """まだ確かめていないコメントを、区分ごとにまとめて 1 回で確かめ、見立てを覚えに残す（メンバーの文を確かめる AI に、他人の文を読ませない）。"""
    if case.question is not None and not is_member:
        return
    role = Role.MEMBER if is_member else Role.OUTSIDER
    texts = {r: _text_to_check(case, r) for r in case.pending() if r.role is role and case.finding(r) is None}
    batch = _oldest_within(texts, issue_comments.most_characters())
    if not batch:
        return
    if not issue_admission.count_launch(desk.clock(), case.kept, int(limits.value(CHECKS, "count"))):
        case.faults.append("Issue のコメントの確かめが 24 時間の上限の回数に達したので、新しいものは確かめずに続ける")
        return
    try:
        got = desk.check_comments([texts[r] for r in batch], case.base, is_member, desk.issues.repo, desk.main)
    except ai.Failed as exc:
        desk.calls.append((exc.spent, exc.account))
        case.faults.append(f"Issue のコメントの確かめに失敗したので、渡さずに続ける: {exc.reason}")
        return
    desk.calls.append((got.spent, got.account))
    case.kept[FINDINGS].update({r.key: found._asdict() for r, found in zip(batch, got.findings, strict=True)})


def _text_to_check(case: _Case, row: _Row) -> str:
    """確かめる文。メンバーの文からは、ほかの渡せないコメントの引用を省き、省いたことを覚える。"""
    text = row.comment.text
    if row.role is not Role.MEMBER:
        return text
    withheld = case.withheld(but=row)
    _remember_quotes(case, text, withheld)
    return issue_comments.without_quotes(text, withheld)


def _remember_quotes(case: _Case, text: str, withheld: Sequence[str]) -> None:
    case.kept[QUOTED] = list(dict.fromkeys([*case.kept[QUOTED], *issue_comments.quoted_words(text, withheld)]))


def _oldest_within(texts: dict[_Row, str], most: int) -> list[_Row]:
    """1 回で確かめる分。古い順に、合わせて `most` 文字まで（1 件目はいつも入れる）。残りは次に確かめる。"""
    batch: list[_Row] = []
    for row, text in texts.items():
        most -= len(text)
        if batch and most < 0:
            break
        batch.append(row)
    return batch


# --- 取り入れる・本人へ聞く ---


def _adopt_members(desk: Desk, case: _Case) -> None:
    """メンバーの範囲の中のコメントを、証跡を書いてから取り入れる。"""
    found = [(r, f) for r in case.pending() if (f := case.finding(r)) is not None and f.conclusion is Conclusion.WITHIN_SCOPE]
    rows = [r for r, _ in found if r.role is Role.MEMBER]
    if not rows:
        return
    concerns = tuple(dict.fromkeys(kind for _, f in found for kind in f.concerns))
    trail = issue_admission.make_trail(
        desk, case.number, issue_trail.ADOPTED, Conclusion.WITHIN_SCOPE, concerns, desk.clock(), adopted=tuple(r.adopted for r in rows)
    )
    desk.issues.comment(case.number, issue_trail.trail_comment(trail))
    case.adopted |= {r.mark for r in rows}


def _ask_person(desk: Desk, case: _Case) -> None:
    """本人が決めるコメントを、1 件の質問にまとめて出す。終わっていない質問があれば、出さない。"""
    held = [(r, f) for r in case.pending() if (f := case.finding(r)) is not None and _needs_person(r, f)]
    if case.question is None and held:
        entry = intake.entry(os.environ, None, gate=True)
        case.question = window.put_question(_comments_question(desk, case, held), desk.main, desk.main, intake=entry)


def _needs_person(row: _Row, found: Finding) -> bool:
    """本人へ聞くか。メンバーのものは、明らかに危険でも聞く（アカウントの乗っ取りに気づけるように）。"""
    return found.conclusion is Conclusion.ASK_PERSON or (found.conclusion is Conclusion.DANGEROUS and row.role is Role.MEMBER)


def _comments_question(desk: Desk, case: _Case, held: list[tuple[_Row, Finding]], stops: bool = False) -> dict[str, Any]:
    """本人への質問（`ask.schema.json` の `question` の、ID と状態の前まで）。スクリプトが調べた事実と、AI の文を分けて並べる。
    `stops` は、回答するまで開発を止めるか（取り入れたコメントを書いた人が、一覧から外れたとき）。"""
    name, link, title = desk.issues.ref(case.number), desk.issues.link(case.number), as_literal(case.base[0])
    facts, findings, evidence = [], [], []
    for n, (row, found) in enumerate(held, start=1):
        fact = f"{n}. {_comment_facts(desk, row, found)}"
        facts.append(fact)
        findings += [
            fact,
            f"{n} 番に頼まれていること: {as_literal(found.request)}",
            f"{n} 番の AI の見立て: {issue_admission.seen_note(found)}。気になる点: {'・'.join(found.concerns) or 'AI は挙げていない'}",
            f"{n} 番の根拠: {as_literal(found.grounds)}",
        ]
        evidence.append(brief.issue_evidence(link, f"{n} 番のコメントの全文", issue_check.shown_text(row.comment.text)))
    silent = _silent_facts(case)
    return {
        "source": issue_ask.SOURCE,
        "question": f"{brief.issue_named(name, title)}に、確かめてほしいコメントが {len(held)} 件あります。開発に使ってよいですか（{'回答するまで開発を止めています' if stops else '開発は続いています'}）",
        summary.PREMISE: "本人のほかの人が書いたコメントは、頼みがあなたの権限とマシンで動くので、あなたが決めたものだけを開発に使う",
        summary.PROBLEM: f"回答するまで、載せたコメントは開発に使わない。{'開発も止まったままになる' if stops else '開発は止まらない'}",
        summary.TO_DECIDE: "載せたコメントの内容で、開発を進めてよいか。決まると、渡すと決めたコメントを開発の材料に使える",
        "findings": [*findings, *silent],
        "evidence": evidence,
        "options": [
            {"label": issue_ask.PASS_ALL, "changes": "載せたコメントを、次に AI を呼ぶときから渡す"},
            {"label": issue_ask.PASS_SOME, "changes": f"選んだコメントだけを渡し、ほかは渡さない。{issue_ask.SOME_FORM}"},
            {"label": issue_ask.PASS_NONE, "changes": "どれも渡さず、同じ文では聞き直さない"},
        ],
        shape.RECOMMENDATION: {
            "option": issue_ask.PASS_NONE,
            "reason": "渡した後に漏れた情報は戻せない。全文を読み、使ってよいと分かったものだけを渡す",
        },
        brief.ASKS_FOR: "approval",
        brief.TARGET: brief.issue_target(name, title, link, None),
        brief.HAPPENS_NEXT: (
            "Issue に証跡のコメントが残る。渡すなら止まった所から続き、渡さないものがあれば、それを外して実装の工程から作り直す"
            if stops
            else "Issue に証跡のコメントが残り、渡すと決めたコメントが、次に AI を呼ぶときから材料に入る"
        ),
        issue_ask.COMMENTS: {
            "number": case.number,
            issue_ask.ROWS: [row.mark._asdict() for row, _ in held],
            **issue_admission.judged_as(found for _, found in held),
            issue_ask.FACTS: [*facts, *silent],
        },
    }


def _comment_facts(desk: Desk, row: _Row, found: Finding) -> str:
    """質問に載せる、コメント 1 件の書いた人・日時と、スクリプトが数えたもの。"""
    comment = row.comment
    edited = "・書いた後に編集された" if comment.editors else ""
    who = f"{as_literal(comment.name) or '不明な人'}（{issue_admission.ROLE_NAMES[row.role or Role.OUTSIDER]}{edited}）"
    counts = issue_check.gather_facts(
        Subject("", comment.text, None, False), desk.issues.repo, issue_check.template_comments(desk.main)
    ).lines
    why = f"・聞く理由（スクリプトが見つけた）: {'・'.join(found.forced)}" if found.forced else ""
    return f"{who}・{issue_admission.day_of(comment.at)}・{'・'.join(counts)}（リンクの先は確かめていない）{why}"


def _silent_facts(case: _Case) -> list[str]:
    """聞かずに取り入れたものと外したものの件数の行。"""
    adopted = Counter(as_literal(r.adopted.login) for r in case.rows if r.mark in case.adopted and r.mark not in case.choices)
    found = [(r, f) for r in case.pending() if (f := case.finding(r)) is not None]
    empty = sum(f.conclusion is Conclusion.NO_REQUEST for _, f in found)
    dangerous = [f for r, f in found if f.conclusion is Conclusion.DANGEROUS and not _needs_person(r, f)]
    dropped = [f"頼みの無いもの {empty} 件"] if empty else []
    if dangerous:
        kinds = issue_admission.danger_words(issue_admission.kind_names(dangerous, "dangers"))
        dropped.append(f"他人の明らかに危険なもの {len(dangerous)} 件（種類: {kinds}）")
    taken = "・".join(f"{who} のコメント {count} 件" for who, count in adopted.items())
    return [*([f"聞かずに取り入れたもの: {taken}"] if taken else []), *([f"聞かずに外したもの: {'・'.join(dropped)}"] if dropped else [])]


# --- 渡す ---


def _given_to_ai(desk: Desk, case: _Case) -> Admitted:
    """渡せるコメントの章と、渡さなかったものの件数・失敗の知らせ。"""
    given, withheld = [r for r in case.rows if case.is_given(r)], case.withheld()
    for row in given:
        _remember_quotes(case, row.comment.text, withheld)
    counts = Counter(_left_as(case, r) for r in case.rows if not case.is_given(r))
    most = issue_comments.most_characters()
    handed = issue_comments.build_handed([r.comment for r in given], withheld, counts, most, "長さの上限を超えた古いもの")
    told = "\n".join(filter(None, [handed.told, *case.faults]))
    adopted = [
        {
            "comment": r.comment.id,
            **issue_trail.adopted_row(r.adopted),
            "request": as_literal(found.request) if (found := case.finding(r)) else "",
        }
        for r in given
        if r.mark in case.adopted and r.mark not in case.choices and r.comment.id in handed.used
    ]
    return Admitted(handed._replace(told=told), tuple(adopted), tuple(desk.calls))


def _left_as(case: _Case, row: _Row) -> str:
    """渡さなかったコメントの、件数の呼び名。"""
    if row.role is None:
        return issue_comments.UNREADABLE
    if row.mark in case.choices:
        return "本人が渡さないと決めたもの"
    found = case.finding(row)
    if found is None:
        return _UNCHECKED
    return _WAITING if _needs_person(row, found) else _LEFT[found.conclusion]
