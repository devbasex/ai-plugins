"""基準の内容の現状固定（#7742）: 構造を変えても `build_baseline` の返りが変わらないことを見る。承認の判定は test_issue_approval.py が見る。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from ndf.domains.run import issue_trail
from ndf.domains.run.issue_authorship import Baseline, Unused, build_baseline
from ndf.domains.run.issue_history import Authorship, Version
from ndf.domains.run.issue_members import Members
from ndf.domains.run.issue_trail import Trail

ME, MATE, OTHER = 1001, 1002, 1009
TEAM = Members(ME, frozenset({MATE}))
FIRST, MORE, LAST = "一", "一\n二", "一\n二\n三"


def at(minute: int) -> str:
    return f"2026-12-30T10:{minute:02d}:00Z"


def version(by: int, minute: int, text: Optional[str]) -> Version:
    return Version(by, "", at(minute), text)


def issue(titles: Sequence[Version], bodies: Sequence[Version]) -> Authorship:
    return Authorship(str(titles[-1].text), str(bodies[-1].text), tuple(titles), tuple(bodies), settled=True)


def approved(title: str, body: str, minute: int) -> Trail:
    return Trail("approved", "o/r#1", ME, "octo-owner", at(minute), "ask_person", issue_trail.content_digest(title, body))


def adopted(part: issue_trail.Part, written: Version) -> tuple[str, str, int, str]:
    return part, issue_trail.version_digest(part, str(written.text)), int(written.by or 0), written.at


def test_他人の_Issue_は_承認も守りの始まりも無ければ_基準の内容が無い() -> None:
    now = issue([version(OTHER, 0, "題")], [version(OTHER, 0, FIRST)])
    assert build_baseline(now, TEAM) is None
    assert build_baseline(now, TEAM, approvals=[approved("題", "履歴に無い", 9)]) is None


def test_積まない書き換えは_題と本文を合わせて古い順に並び_害の無いものを見分ける() -> None:
    edited = [version(OTHER, 3, "題の変更")], [version(OTHER, 2, f"{FIRST}  "), version(OTHER, 4, LAST)]
    now = issue([version(ME, 0, "題"), *edited[0]], [version(ME, 0, FIRST), *edited[1]])
    unused = (Unused("body", edited[1][0], True), Unused("title", edited[0][0], False), Unused("body", edited[1][1], False))
    assert build_baseline(now, TEAM) == Baseline("題", FIRST, unused)


def test_守りの始まりから始めれば_だれが書いたかによらずその時の文を使い_後の承認があればそこから始める() -> None:
    later = version(OTHER, 5, LAST)
    now = issue([version(OTHER, 0, "題")], [version(OTHER, 0, FIRST), version(OTHER, 2, MORE), later])
    assert build_baseline(now, TEAM, since=at(3)) == Baseline("題", MORE, (Unused("body", later),))
    old = build_baseline(now, TEAM, approvals=[approved("題", FIRST, 6)], since=at(3))
    assert old == Baseline("題", MORE, (Unused("body", later),))  # 守りの始まりより前の内容の承認は使わない
    new = build_baseline(now, TEAM, approvals=[approved("題", LAST, 6)], since=at(3))
    assert new is not None and (new.body, new.unused) == (LAST, ())
    assert [(t.key.split(":")[0], t.before, t.after) for t in new.taken] == [("approved", ("題", MORE), ("題", LAST))]


def test_承認を重ねると_承認ごとの前と後の文を古い順に残す() -> None:
    now = issue([version(OTHER, 0, "題")], [version(OTHER, 0, FIRST), version(OTHER, 2, MORE)])
    found = build_baseline(now, TEAM, approvals=[approved("題", MORE, 3), approved("題", FIRST, 1)])
    assert found is not None and (found.title, found.body, found.unused, found.adopted) == ("題", MORE, (), ())
    assert [(t.before, t.after) for t in found.taken] == [(None, ("題", FIRST)), (("題", FIRST), ("題", MORE))]


def test_取り入れたメンバーの文は_作成したときの文も含めて古い順に残り_本人の文は残らない() -> None:
    titles = [version(MATE, 0, "題"), version(MATE, 4, "題の変更")]
    bodies = [version(MATE, 0, FIRST), version(ME, 1, MORE), version(MATE, 2, LAST), version(MATE, 3, f"{LAST}  ")]
    kept = frozenset({*(adopted("title", v) for v in titles), *(adopted("body", v) for v in bodies if v.by == MATE)})
    found = build_baseline(issue(titles, bodies), TEAM, kept)
    assert found is not None and (found.title, found.body, found.unused) == ("題の変更", f"{LAST}  ", ())
    assert found.adopted == (("title", titles[0]), ("body", bodies[0]), ("body", bodies[2]), ("body", bodies[3]), ("title", titles[1]))
    # 害の無い違いだけの取り入れは、証跡に残さない
    assert [(t.before, t.after) for t in found.taken] == [
        (("題", f"{LAST}  "), ("題の変更", f"{LAST}  ")),
        (("題の変更", MORE), ("題の変更", LAST)),
    ]


def test_題か本文の積むバージョンの中身が無ければ_基準の内容が無い() -> None:
    whole = [version(ME, 0, FIRST), version(ME, 2, MORE)]
    lost = [version(ME, 0, FIRST), version(OTHER, 1, None), version(ME, 2, MORE)]
    assert build_baseline(issue(whole, lost), TEAM) is None
    assert build_baseline(issue(lost, whole), TEAM) is None
