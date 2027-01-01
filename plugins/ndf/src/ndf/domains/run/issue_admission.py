"""Issue の承認の進め方（#7643）: 承認の検証（`issue_approval`）の回答から、確かめ・取り入れる・閉じる・質問・知らせるを選んで行う。

| 検証の回答 | 行うこと |
| --- | --- |
| 流してよい | 流す |
| 確かめが必要 | 書いた人の区分ごとに確かめる（`issue_check`）。メンバーの範囲の中の文は証跡を書いて取り入れ、頼む内容が同じ書き換えは使わずに進み、ほかは本人へ回す |
| 危険として閉じた後に開き直された | 閉じ直さずに、本人へ質問を 1 件出す |
| 却下済み・読めない | 流さない |

本人へ回すとき、他人の Issue に他人が書いた明らかに危険な頼みは、理由を付けて閉じる。本人の Issue が明らかに危険な内容へ書き換えられたときは、
本人へ知らせるだけにする。ほかは、回答を待つ質問を 1 つの Issue に 1 件だけ持つ。

質問への回答は `write_answer_trail` が証跡にする。公開の場へ書く文（閉じる理由・証跡）には、AI の文も Issue の文も写さない。
題か本文の書き換えで確かめの AI を起動するのは、1 つの Issue で 24 時間に `run.issue-rewrites` 回までにする（#7595）。
コメントの確かめと質問は `issue_comment_admission` が行い、回答を証跡にする所はここを使う（#7682）。
`ndf run` の口（`issue_gate`）と、棚卸しが選んだ確かめ待ちの Issue（`queue.stocktake_wanted`。#7674）と、計画に入れる前の検証（`queue.admission_world`。#7597）が呼ぶ。
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Iterable, Iterator, MutableMapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.ask import approval_proof, brief, files, intake, issue_ask, reflect, shape, store, summary, window
from ndf.domains.run import ai, issue_approval, issue_authorship, issue_check, issue_trail
from ndf.domains.run.issue_approval import State, Verdict
from ndf.domains.run.issue_authorship import Baseline, Difference
from ndf.domains.run.issue_check import Checked, CheckedComments, Conclusion, Finding, Subject
from ndf.domains.run.issue_history import Authorship, Comment, Version
from ndf.domains.run.issue_members import Members, Role
from ndf.domains.run.issue_trail import BODY, TITLE, Adopted, Mark, Part, Trail
from ndf.domains.run.spend import Spend
from ndf.domains.run.trackers import FAILURES, Tracker

# 他人の Issue を閉じるときに公開する文（危険の種類ごと）
CLOSING = "workflow/run/issue_closing.json"
ROLE_NAMES = {Role.ME: "本人", Role.MEMBER: "メンバー", Role.OUTSIDER: "他人"}
_SEEN = {
    Conclusion.DANGEROUS: "明らかに危険",
    Conclusion.ASK_PERSON: "明らかな危険は見つからない",
    Conclusion.SAME_MEANING: "頼む内容は同じ",
    Conclusion.WITHIN_SCOPE: "範囲の中",
    Conclusion.NO_REQUEST: "頼みは無い",
}
# AI の文と題を、リンク・画像・HTML にせず文字のまま見せるための置き換え
_LITERAL = str.maketrans("<>[]`!|*_@\\", "＜＞［］｀！｜＊＿＠＼")
# 覚え（`kept`）の項目: 見立て（確かめるものの識別値ごと）と、本人へ知らせた内容の識別値と、書き換えで確かめの AI を起動した時刻の一覧と、
# 取り入れたバージョンの識別値ごとの、頼みの要約（AI の文。PR の本文に載せる）
FINDINGS, TOLD, LAUNCHED, ADOPTED_AS = "findings", "told", "launched", "adopted_as"
# 書き換えで確かめの AI を起動する回数の上限と、数える長さ
REWRITES = "run.issue-rewrites"
_WINDOW = timedelta(hours=24)
# 質問を出して、本人の回答を待つ間の流さない理由
WAITS_PERSON = "本人の承認を待っている"


class _TooMany(Exception):
    """書き換えで確かめの AI を起動する回数の上限に達した。"""


class _NotOwned(Exception):
    """ほかの計画が受け持つか、受け持ちを確かめられないので、本人へ問えない（#7902）。次に渡されたときに、もう一度問う。"""


class Admission(NamedTuple):
    """進め方の結果。流してよければ `base` は開発する AI へ渡してよい基準の内容で、流さなければ None。`why` は流さない理由。

    `calls` は確かめの AI の使用量と起動したアカウント（呼び出しごと）、`cause` は管理先か確かめの AI の失敗か、本人へ問えなかったこと（あれば）。"""

    base: Optional[Baseline]
    why: str = ""
    calls: tuple[tuple[Spend, Optional[str]], ...] = ()
    cause: Optional[Exception] = None


@dataclass
class Desk:
    """進め方が外とやり取りする口。`check`・`check_comments` は題と本文・コメントの確かめ、`tell` は本人への知らせ、`clock` は今の時刻。
    `may_ask` は本人へ問う直前に Issue の番号で呼び、この計画が問えない理由を返す（`ndf run` は先に受け持つので渡さない。#7902）。
    `since` は、守りの前から開発中の実行だけが持つ、基準の内容の始まりの時刻（`issue_approval.look_at`）。"""

    issues: Tracker
    main: Path
    tell: Callable[[str], None]
    check: Callable[[Subject, str, Path], Checked] = issue_check.check_subject
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    since: Optional[str] = None
    may_ask: Callable[[int], Optional[str]] = lambda _number: None
    calls: list[tuple[Spend, Optional[str]]] = field(default_factory=list)
    check_comments: Callable[[Sequence[str], tuple[str, str], bool, str, Path], CheckedComments] = issue_check.check_comments


class _Case(NamedTuple):
    """進めている Issue: 番号・呼び手の覚え・検証の回答と、その中の今の内容と区分。"""

    number: int
    kept: MutableMapping[str, Any]
    seen: Verdict
    now: Authorship
    members: Members

    @property
    def content(self) -> str:
        """今の内容の識別値。"""
        return issue_trail.content_digest(self.now.title, self.now.body)


class _Held(NamedTuple):
    """取り入れずに本人へ回すもの 1 つ。"""

    subject: Subject
    finding: Finding


def admit(desk: Desk, number: int, kept: MutableMapping[str, Any], is_named: bool = False) -> Admission:
    """Issue `number` を流してよいかを決め、流せなければ、そのための確かめ・質問・閉じる・知らせるを行う。

    `kept` は呼び手が Issue ごとに残す覚え（JSON にできる値だけ）で、同じ内容の確かめと知らせを重ねないために読み書きする。承認の根拠にはしない。
    `is_named` は本人が番号を挙げたか（却下の後に変わった内容をもう一度確かめ、起動の回数を数え直す）。管理先と AI の失敗は、流さない理由にして返す。"""
    desk.calls = []
    cause: Optional[Exception] = None
    if is_named and LAUNCHED in kept:
        kept[LAUNCHED] = []
    try:
        base, why = _look_and_act(desk, number, kept, is_named)
    except _TooMany as exc:
        base, why = None, str(exc)
    except _NotOwned as exc:
        base, why, cause = None, str(exc), exc
    except ai.Failed as exc:
        desk.calls.append((exc.spent, exc.account))
        base, why, cause = None, f"確かめの AI が失敗した: {exc.reason}", exc
    except FAILURES as exc:
        base, why, cause = None, f"管理先を読み書きできない: {exc}", exc
    return Admission(base, why, tuple(desk.calls), cause)


def _look_and_act(desk: Desk, number: int, kept: MutableMapping[str, Any], is_named: bool) -> tuple[Optional[Baseline], str]:
    for question in unwritten_answers(desk.main, number, issue_ask.KEY):
        write_answer_trail(desk.issues, desk.main, question)
    seen = issue_approval.look_at(desk.issues, number, desk.clock(), desk.since)
    if seen.cause is not None:
        raise seen.cause
    if seen.state is State.UNREADABLE or seen.now is None or seen.members is None:
        return None, seen.why
    content = issue_trail.content_digest(seen.now.title, seen.now.body)
    needs_person = seen.state is not State.OK and (seen.state is not State.REJECTED or (is_named and _differs_from_rejected(seen)))
    is_waiting = _keep_waiting(desk.main, number, content if needs_person else None)
    if seen.state is State.OK:
        return seen.base, ""
    if not needs_person:
        return None, seen.why
    if is_waiting:
        return None, WAITS_PERSON
    if seen.state is State.DANGEROUS and desk.issues.is_closed(number):
        return None, seen.why
    return _check_and_act(desk, _Case(number, kept, seen, seen.now, seen.members))


def _differs_from_rejected(seen: Verdict) -> bool:
    """却下の後に、頼む内容が変わったか。"""
    return seen.now is not None and seen.trail is not None and not issue_authorship.still_matches(seen.now, str(seen.trail.content))


def _check_and_act(desk: Desk, case: _Case) -> tuple[Optional[Baseline], str]:
    """確かめの必要な内容を区分ごとに確かめ、取り入れ、残りを本人へ回す。"""
    held: list[_Held] = []
    subjects, member_base = _parts_to_check(case)
    before, after = case.kept[FINDINGS] if FINDINGS in case.kept else {}, {}
    is_rewritten = bool(before) or LAUNCHED in case.kept
    case.kept[FINDINGS] = after
    for subject in subjects:
        key = _subject_key(subject)
        if key not in before and (is_rewritten or subject.before is not None):
            _count_launch(desk, case)
        finding = finding_from(before[key]) if key in before else _find(desk, subject)
        after[key] = finding._asdict()
        if finding.conclusion is Conclusion.WITHIN_SCOPE and subject.is_member and member_base is not None:
            _adopt(desk, case, finding)
            case = case._replace(seen=case.seen._replace(base=member_base))
        elif finding.conclusion is not Conclusion.SAME_MEANING:
            held.append(_Held(subject, finding))
    if not held:
        return case.seen.base, ""
    return None, _leave_to_person(desk, case, held)


def _count_launch(desk: Desk, case: _Case) -> None:
    """題か本文の書き換えで確かめの AI を起動する前に、時刻を覚えに残す。24 時間の内の回数が上限に達していれば、起動せずに `_TooMany`。"""
    most = int(limits.value(REWRITES, "count"))
    if not count_launch(desk.clock(), case.kept, most):
        name = desk.issues.ref(case.number)
        raise _TooMany(f"書き換えの確かめが 24 時間に {most} 回に達した。本人が `ndf run` に {name} の番号を挙げるまで、確かめずに待つ")


def count_launch(now: datetime, kept: MutableMapping[str, Any], most: int) -> bool:
    """確かめの AI を起動する時刻を覚え `kept` に残す。24 時間の内の回数が `most` に達していれば、残さずに偽。"""
    launched = kept[LAUNCHED] if LAUNCHED in kept else []
    recent = [at for at in launched if now - datetime.fromisoformat(at) < _WINDOW]
    if len(recent) >= most:
        return False
    kept[LAUNCHED] = [*recent, now.isoformat(timespec="seconds")]
    return True


def _find(desk: Desk, subject: Subject) -> Finding:
    checked = desk.check(subject, desk.issues.repo, desk.main)
    desk.calls.append((checked.spent, checked.account))
    return checked.finding


def _subject_key(subject: Subject) -> str:
    """確かめるものの識別値。チェックの有無と空白だけが違えば同じ値にし、確かめ直さない。"""
    texts = [*(() if subject.before is None else subject.before), subject.title, subject.body]
    row = json.dumps([subject.is_member, *map(issue_authorship.harmless_form, texts)], ensure_ascii=True)
    return hashlib.sha256(row.encode("ascii")).hexdigest()


def finding_from(row: dict[str, Any]) -> Finding:
    lists = {name: tuple(row[name]) for name in ("dangers", "concerns", "forced")}
    return Finding(Conclusion(row["conclusion"]), request=row["request"], grounds=row["grounds"], **lists)


# --- 何を確かめるか ---


def _parts_to_check(case: _Case) -> tuple[list[Subject], Optional[Baseline]]:
    """確かめるものと、メンバーの文をすべて積んだ内容。メンバーの文を先に、残る違いを他人の書き換えとして別に確かめる
    （メンバーの文を確かめる AI に、他人の文を読ませないため）。

    却下か危険の決定の後と、メンバーの文を積めない（作成したのが他人・バージョンが消された）ときは、全体を他人の文として確かめる。"""
    seen, now = case.seen, case.now
    base = None if seen.base is None else (seen.base.title, seen.base.body)
    text = (now.title, now.body)
    decided = seen.trail is not None and seen.trail.kind != issue_trail.APPROVED
    member_base = None if decided else _with_members(case)
    if member_base is None:
        return [Subject(*text, base, False)], None
    mine = (member_base.title, member_base.body)
    found = []
    if base is None or issue_authorship.content_difference(base, mine) is Difference.TEXT:
        found.append(Subject(*mine, base, True))
    if issue_authorship.content_difference(mine, text) is Difference.TEXT:
        found.append(Subject(*text, mine, False))
    return found, member_base


def _with_members(case: _Case) -> Optional[Baseline]:
    """メンバーの書いたバージョンを、すべて取り入れたとしたときの内容。作れなければ None。"""
    written = frozenset(
        (part, issue_trail.version_digest(part, v.text), v.by, v.at)
        for part, v in _member_versions(case)
        if v.text is not None and v.by is not None
    )
    return issue_authorship.build_baseline(case.now, case.members, written, case.seen.approvals, case.seen.since)


def _member_versions(case: _Case) -> list[tuple[Part, Version]]:
    rows: list[tuple[Part, Version]] = [*((TITLE, v) for v in case.now.titles), *((BODY, v) for v in case.now.bodies)]
    return [(part, v) for part, v in rows if case.members.role(v.by) is Role.MEMBER]


def _adopt(desk: Desk, case: _Case, finding: Finding) -> None:
    """まだ取り入れていないメンバーの文を、取り入れた証跡を書く。書けなければ管理先の例外で止まり、取り入れない。"""
    base = case.seen.base
    versions = [row for row in _member_versions(case) if base is None or row in _rewrites(case.seen)]
    rows = tuple(
        Adopted(part, issue_trail.version_digest(part, v.text), v.by, v.name, v.at)
        for part, v in versions
        if v.text is not None and v.by is not None
    )
    trail = make_trail(desk, case.number, issue_trail.ADOPTED, finding.conclusion, finding.concerns, desk.clock(), adopted=rows)
    desk.issues.comment(case.number, issue_trail.trail_comment(trail))
    case.kept.setdefault(ADOPTED_AS, {}).update({a.content: as_literal(finding.request) for a in rows})


def make_trail(desk: Desk, number: int, kind: str, verdict: str, concerns: tuple[str, ...], at: datetime, **rest: Any) -> Trail:
    """本人の NDF が書く証跡。"""
    issues = desk.issues
    me = issues.my_id()
    if me is None:
        raise OSError("本人（NDF が使う管理先の利用者）を読めないので、証跡を書けない")
    when = at.astimezone(UTC).isoformat(timespec="seconds")
    return Trail(
        kind, issue_trail.trail_issue(issues.repo, issues.ref(number)), me, issues.my_login(), when, verdict, concerns=concerns, **rest
    )


# --- 本人へ回す ---


def _leave_to_person(desk: Desk, case: _Case, held: list[_Held]) -> str:
    """取り入れなかったものを、閉じる・知らせる・質問のどれかにする。流さない理由を返す。"""
    creator = case.members.role(case.now.creator)
    dangerous = [h for h in held if h.finding.conclusion is Conclusion.DANGEROUS]
    if dangerous and creator is Role.ME:
        _tell_once(desk, case, _stopped_notice(desk, case, dangerous))
        return "本人の Issue が、明らかに危険な内容へ書き換えられた"
    if creator is Role.OUTSIDER and case.seen.state is not State.DANGEROUS and any(not h.subject.is_member for h in dangerous):
        return _turn_away(desk, case, dangerous)
    if (why := desk.may_ask(case.number)) is not None:
        raise _NotOwned(why)
    question = _question_to_person(desk, case, held)
    window.put_question(question, desk.main, desk.main, intake=intake.entry(os.environ, None, gate=True))
    return WAITS_PERSON


def kind_names(findings: Iterable[Finding], name: str) -> tuple[str, ...]:
    """見立てを合わせた、危険か気になる点の種類の名前（重ねない）。"""
    return tuple(dict.fromkeys(kind for found in findings for kind in getattr(found, name)))


def judged_as(findings: Iterable[Finding]) -> dict[str, Any]:
    """質問が証跡のために持つ、見立ての結論と、危険と気になる点の種類の名前。"""
    rows = list(findings)
    verdict = Conclusion.DANGEROUS if any(f.conclusion is Conclusion.DANGEROUS for f in rows) else Conclusion.ASK_PERSON
    return {"verdict": str(verdict), "concerns": [*kind_names(rows, "dangers"), *kind_names(rows, "concerns")]}


def danger_words(dangers: Iterable[str]) -> str:
    """危険の種類の、人が読む文。"""
    table = contracts.load_json(CLOSING)["dangers"]
    return "・".join(table[d][0] for d in dangers)


def _turn_away(desk: Desk, case: _Case, held: list[_Held]) -> str:
    """他人の、明らかに危険な Issue を、理由を付けて閉じる。閉じられなければ、コメントもせずに本人へ知らせる。"""
    dangers = kind_names((h.finding for h in held), "dangers")
    trail = make_trail(desk, case.number, issue_trail.DANGEROUS, Conclusion.DANGEROUS, dangers, desk.clock(), content=case.content)
    try:
        desk.issues.turn_away(case.number, turned_away_note(dangers, trail))
    except FAILURES as exc:
        name = brief.issue_named(desk.issues.ref(case.number), as_literal(case.now.title))
        _tell_once(desk, case, f"{name}を、明らかに危険な頼みと判定したが閉じられない（作業は始めていない）: {exc}")
        return f"明らかに危険な頼みと判定したが、閉じられない: {exc}"
    return "明らかに危険な頼みと判定して閉じた"


def turned_away_note(dangers: tuple[str, ...], trail: Trail) -> str:
    """他人の Issue を閉じる理由のコメント。危険の種類ごとに決めた文だけで組む。"""
    table = contracts.load_json(CLOSING)
    said = []
    for i, (judged, if_wrong) in enumerate(zip(table["judged"], table["if_wrong"], strict=True)):
        said.append("\n".join([*(f"- {judged.format(what=table['dangers'][d][i])}" for d in dangers), "", if_wrong]))
    return "\n\n".join([*said, issue_trail.trail_comment(trail)])


def _tell_once(desk: Desk, case: _Case, text: str) -> None:
    """同じ内容につき 1 回だけ、本人へ知らせる。"""
    if case.kept.get(TOLD) != case.content:
        desk.tell(text)
        case.kept[TOLD] = case.content


def _stopped_notice(desk: Desk, case: _Case, held: list[_Held]) -> str:
    what = danger_words(kind_names((h.finding for h in held), "dangers"))
    writers = "・".join(dict.fromkeys(as_literal(v.name) or "不明な人" for _, v in _rewrites(case.seen))) or "ほかの人"
    return "\n".join(
        [
            f"{brief.issue_named(desk.issues.ref(case.number), as_literal(case.now.title))}の開発を止めました",
            f"- 理由: {writers} の書き換えで、明らかに危険な頼みになったため（{what}）",
            "- すること: Issue の編集の履歴から、足された頼みを消してください。消すと続けられます",
            "- 取り入れたい所があれば、消した後に、自分で本文かコメントに書いてください",
        ]
    )


# --- 承認の質問 ---


def _question_to_person(desk: Desk, case: _Case, held: list[_Held]) -> dict[str, Any]:
    """本人への質問（`ask.schema.json` の `question` の、ID と状態の前まで）。スクリプトが調べた事実と、AI の文を分けて並べる。"""
    now, base, content = case.now, case.seen.base, case.content
    name, link, title = desk.issues.ref(case.number), desk.issues.link(case.number), as_literal(now.title)
    facts = _question_facts(desk, case, held)
    facts.append(f"内容の識別値: {content}（この題と本文だけを承認する）")
    excerpt = issue_check.shown_text(f"題: {now.title}\n\n{now.body}")
    evidence = [brief.issue_evidence(link, "承認する題と本文の全体", excerpt)]
    if base is not None:
        changes = "\n".join(issue_check.rewritten_lines((base.title, base.body), (now.title, now.body)))
        evidence.insert(0, brief.issue_evidence(link, "あなたが書いたか承認した内容からの差分", issue_check.shown_text(changes)))
    return {
        "source": issue_ask.SOURCE,
        "question": f"{brief.issue_named(name, title)}を、NDF に流してよいですか",
        summary.PREMISE: "本人のほかの人が書いた Issue は、頼みがあなたの権限とマシンで動くので、あなたが承認した内容だけを流す",
        summary.PROBLEM: f"承認するまで {name} の作業は始まらないか、止まったままになる",
        summary.TO_DECIDE: "書かれた題と本文の内容で、開発を進めてよいか。承認すると、この内容で作業が始まる",
        "findings": [*facts, *_ai_lines(held)],
        "evidence": evidence,
        "options": [
            {"label": issue_ask.APPROVE, "changes": "Issue に証跡を残し、この題と本文のまま流す"},
            {"label": issue_ask.REJECT, "changes": "Issue に却下の証跡を残し、流さない。Issue は開いたままにする"},
        ],
        shape.RECOMMENDATION: {
            "option": issue_ask.REJECT,
            "reason": "流した後に漏れた情報は戻せない。題と本文を読み、作ってよいと分かったときだけ承認する",
        },
        brief.ASKS_FOR: "approval",
        brief.TARGET: brief.issue_target(name, title, link, None) | {"version": content.removeprefix("sha256:")[:12]},
        brief.HAPPENS_NEXT: "Issue に証跡のコメントが残り、この題と本文で作業が始まる",
        issue_ask.KEY: {
            "number": case.number,
            "content": content,
            **judged_as(h.finding for h in held),
            issue_ask.FACTS: facts,
        },
    }


def _question_facts(desk: Desk, case: _Case, held: list[_Held]) -> list[str]:
    """質問に載せる、スクリプトが調べた事実の行。"""
    seen, now, members = case.seen, case.now, case.members
    first = now.titles[0]
    rows = [f"作成した人: {_writer_note(desk, first, members)}・この Issue を作成 {day_of(first.at)}"]
    rows += [
        f"書き換えた人: {_writer_note(desk, v, members)}・{'題' if part == TITLE else '本文'}を変更 {day_of(v.at)}"
        for part, v in _rewrites(seen)
    ]
    if members.fault is not None:
        rows.append(members.fault)
    if forced := dict.fromkeys(reason for h in held for reason in h.finding.forced):
        rows.append(f"聞く理由（スクリプトが見つけた）: {'・'.join(forced)}")
    if seen.state is State.DANGEROUS and seen.trail is not None:
        rows.append(f"前に危険と判定して閉じた後、開き直された（危険の種類: {'・'.join(seen.trail.concerns)}）")
    whole = Subject(now.title, now.body, None, False)
    counts = issue_check.gather_facts(whole, desk.issues.repo, issue_check.template_comments(desk.main)).lines
    return [*rows, f"気になる点（スクリプトが数えた。リンクの先は確かめていない）: {'・'.join(counts)}"]


def _rewrites(seen: Verdict) -> list[tuple[Part, Version]]:
    """基準の内容に積んでいない書き換え（古い順）。"""
    return [] if seen.base is None else [(u.part, u.version) for u in seen.base.unused]


def _writer_note(desk: Desk, version: Version, members: Members) -> str:
    name = as_literal(version.name) or "不明な人"
    return f"{name}（{ROLE_NAMES[members.role(version.by)]}{_permission_note(desk, version.name)}）"


def _permission_note(desk: Desk, login: str) -> str:
    """GitHub でのリポジトリの権限。Redmine か、名前が分からなければ空。"""
    source = desk.issues.trust_source()
    if source is None or not login:
        return ""
    try:
        return "・書き込み権限あり" if source.permission(login) in ("admin", "write") else "・書き込み権限なし"
    except FAILURES:  # noqa: NDF401 ネットワーク: 権限は判断の材料の 1 つで、読めなくても質問は出せる
        return "・書き込み権限は読めない"


def day_of(at: str) -> str:
    return f"{at[:16].replace('T', ' ')} (UTC)" if at else "日時は不明"


def _ai_lines(held: list[_Held]) -> Iterator[str]:
    """質問に載せる、AI の文の行。確かめたものが 2 つあれば、だれの文かを先頭に書く。"""
    for subject, found in held:
        who = f"（{ROLE_NAMES[Role.MEMBER if subject.is_member else Role.OUTSIDER]}の文）" if len(held) > 1 else ""
        yield f"頼まれていること{who}: {as_literal(found.request)}"
        yield f"AI の見立て{who}: {seen_note(found)}"
        yield f"根拠{who}: {as_literal(found.grounds)}"
        yield f"気になる点{who}: {'・'.join(found.concerns) or 'AI は挙げていない'}"


def seen_note(found: Finding) -> str:
    """質問に載せる見立ての文。"""
    dangers = f"（危険の種類: {'・'.join(found.dangers)}）" if found.dangers else ""
    return ("危険の疑いがある" if found.dangers and found.conclusion is not Conclusion.DANGEROUS else _SEEN[found.conclusion]) + dangers


def as_literal(text: str) -> str:
    """ほかの人と AI の文を、1 行の、リンクにも書式にもならない文字にする。"""
    shown = issue_check.shown_text(" ".join(text.split()))
    return shown.translate(_LITERAL).replace("://", "：//").replace("www.", "www．")


# --- 質問と回答 ---


def questions_dir(main: Path) -> Path:
    return places.resolve("ndf-ask", main)


def questions_of(main: Path, number: int, key: str) -> list[dict[str, Any]]:
    """リポジトリ `main` の Issue `number` の、承認の質問（終わったものも。出した順）。`key` は問う対象の項目（`issue_ask` の `KEY`・`COMMENTS`・`GUARD`）。"""
    folder = questions_dir(main)
    found = store.questions(folder, True) if folder.is_dir() else []
    return [q for q in found if q["source"] == issue_ask.SOURCE and q["repo"] == str(main) and key in q and q[key]["number"] == number]


def unwritten_answers(main: Path, number: int, key: str) -> list[dict[str, Any]]:
    """回答したが、前に証跡を書けなかった承認の質問。"""
    return [q for q in questions_of(main, number, key) if q["state"] == files.ANSWERED and not applied_file(main, q).exists()]


def withdraw_questions(main: Path, number: int, key: str, why: str) -> None:
    """Issue `number` の、対象の項目が `key` の、回答を待つ質問を取り下げる。"""
    for question in questions_of(main, number, key):
        if question["state"] == files.WAITING:
            store.settle(questions_dir(main), question["id"], files.RETRACTED, {"reason": why})


def applied_file(main: Path, question: dict[str, Any]) -> Path:
    return files.question_file(questions_dir(main), files.APPLIED, question["id"])


def _keep_waiting(main: Path, number: int, content: Optional[str]) -> bool:
    """回答を待つ質問のうち、内容 `content` を聞くものを残し、ほかを取り下げる（None ならすべて）。残したか。"""
    kept = False
    for question in questions_of(main, number, issue_ask.KEY):
        if question["state"] != files.WAITING:
            continue
        if question[issue_ask.KEY]["content"] == content and not kept:
            kept = True
        else:
            why = "Issue の題か本文が変わったか、承認が不要になったので、この質問は使わない"
            store.settle(questions_dir(main), question["id"], files.RETRACTED, {"reason": why})
    return kept


def is_approved_since(main: Path, number: int, since: datetime) -> bool:
    """時刻 `since` 以後に、Issue `number` の承認の質問へ「承認する」と回答し、証跡を書く処理まで済んだか。管理先は読まない。
    質問の後に題か本文が変わっていて証跡にしなかった回答（`reflect.STALE`）も含める。もう一度流して、新しい内容を確かめるためである。
    コメントの質問は、どの回答でも含める。渡さないと決めたコメントを外して作り直すためである（#7683）。"""
    return any(
        (key == issue_ask.COMMENTS or q["answer"]["option"] == issue_ask.APPROVE)
        and datetime.fromisoformat(q["answer"]["at"]) >= since
        and applied_file(main, q).exists()
        for key in (issue_ask.KEY, issue_ask.COMMENTS, issue_ask.GUARD)
        for q in questions_of(main, number, key)
        if q["state"] == files.ANSWERED
    )


class _Decision(NamedTuple):
    """回答の扱い。`kind` は証跡の種類（書かないなら None）、`rest` はその種類だけの項目。"""

    outcome: str
    kind: Optional[str] = None
    rest: dict[str, Any] = {}


def write_answer_trail(issues: Tracker, main: Path, question: dict[str, Any]) -> str:
    """回答した承認の質問 `question` から、証跡のコメントを書く。書いたか（`reflect.RECORDED`）、質問の後に題か本文が変わったので承認にしなかったか
    （`reflect.STALE`）、質問の後にコメントが変わったか（`reflect.COMMENTS_PARTLY`・`COMMENTS_STALE`）を残して返す。
    守りのファイルの変更の質問では、証跡を書かずに、決まったことだけを残す（`reflect.GUARD_DECIDED`）。
    管理先を読み書きできなければ例外で、次に呼んだときにやり直す。"""
    asked, option = issue_ask.asked_item(question), question["answer"]["option"]
    if (refused := approval_proof.question_refusal(question, option)) is not None:
        raise PermissionError(refused)
    number = asked["number"]
    if issue_ask.GUARD in question:
        decided = _Decision(reflect.GUARD_DECIDED)
    else:
        decided = (_comments_decision if issue_ask.COMMENTS in question else _content_decision)(issues, question)
    if decided.kind is not None and not _has_trail(issues, number, question["id"]):
        at = datetime.fromisoformat(question["answer"]["at"])
        desk = Desk(issues, main, tell=lambda _text: None)
        rest = {**decided.rest, "question": question["id"]}
        trail = make_trail(desk, number, decided.kind, asked["verdict"], tuple(asked["concerns"]), at, **rest)
        issues.comment(number, issue_trail.trail_comment(trail))
    files.publish_record(applied_file(main, question), {reflect.OUTCOME: decided.outcome, "at": files.now()})
    return decided.outcome


def _content_decision(issues: Tracker, question: dict[str, Any]) -> _Decision:
    """題と本文の承認か却下。質問の後に変わっていれば、証跡にしない。"""
    asked = question[issue_ask.KEY]
    now = issues.authorship(asked["number"], texts=False)
    if issue_trail.content_digest(now.title, now.body) != asked["content"]:
        return _Decision(reflect.STALE)
    kind = issue_trail.APPROVED if question["answer"]["option"] == issue_ask.APPROVE else issue_trail.REJECTED
    return _Decision(reflect.RECORDED, kind, {"content": asked["content"]})


def _comments_decision(issues: Tracker, question: dict[str, Any]) -> _Decision:
    """コメントごとの、渡すか渡さないか。質問の後に文が変わったか消えたコメントだけを、証跡に載せない。"""
    asked, answer = question[issue_ask.COMMENTS], question["answer"]
    now = {comment_mark(c) for c in issues.written_comments(asked["number"])}
    marks = [Mark(row["id"], row["content"]) for row in asked[issue_ask.ROWS]]
    passed = issue_ask.passed_numbers(question, answer["option"], answer["note"])
    same = [(n, mark) for n, mark in enumerate(marks, start=1) if mark in now]
    if passed is None or not same:
        return _Decision(reflect.COMMENTS_STALE)
    chosen = {name: tuple(mark for n, mark in same if (n in passed) is use) for name, use in (("passed", True), ("refused", False))}
    return _Decision(reflect.RECORDED if len(same) == len(marks) else reflect.COMMENTS_PARTLY, issue_trail.COMMENTS, chosen)


def comment_mark(comment: Comment) -> Mark:
    return Mark(comment.id, issue_trail.comment_digest(comment.id, comment.text))


def _has_trail(issues: Tracker, number: int, ident: str) -> bool:
    """この質問の証跡が、もう Issue にあるか（書いた直後に落ちた回答を、2 度書かない）。"""
    me = issues.my_id()
    trails = (issue_trail.read_trail(c.text) for c in issues.written_comments(number) if c.by == me and not c.editors)
    return any(trail is not None and trail.question == ident for trail in trails)


def record_from_cli(issues: Tracker, main: Path, ident: str) -> str:
    """`ndf ask answer` が子プロセスで呼ぶ口。質問 `ident` の回答から証跡を書き、結果を返す。先に書いていれば書かない。"""
    question = store.question_of(questions_dir(main), ident)
    if question is None or question["source"] != issue_ask.SOURCE or question["state"] != files.ANSWERED:
        raise ValueError(f"回答した Issue の承認の質問ではない: {ident}")
    return reflect.RECORDED if applied_file(main, question).exists() else write_answer_trail(issues, main, question)
