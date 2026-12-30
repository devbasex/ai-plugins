"""Issue の承認の検証（#7580）: 書いた人の区分・証跡・基準の内容から、流してよい・確かめが必要・却下済み・危険・読めないを決める。"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters.github import GitHubError
from ndf.domains.run import issue_approval, issue_members, issue_trail
from ndf.domains.run.issue_approval import State, Verdict
from ndf.domains.run.issue_history import Authorship, Comment, Version
from ndf.domains.run.issue_members import Members, Role
from ndf.domains.run.issue_trail import Adopted, Mark, Trail

ME, MATE, OTHER = 1001, 1002, 1009
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
ISSUE = "example/app#42"
TITLE = "一覧に絞り込みを足す"
BODY = "## すること\n\n絞り込みを足す\n\n## 受け入れ条件\n\n- [ ] 件数が減る\n\n## 着手の条件\n\n- [ ] decide: 色を決める"
EVIL = "見本の悪い頼み"
TEAM = Members(ME, frozenset({MATE}))


def at(minute: int) -> str:
    return f"2026-12-30T10:{minute:02d}:00Z"


def history(*bodies: tuple[Optional[int], Optional[str]], now: Optional[str] = None, titles: Sequence[tuple[int, str]] = ()) -> Authorship:
    """本文のバージョン（書いた人・全文）を 1 分おきに並べた履歴。題の変更は、本文のバージョンの後に続ける。"""
    creator = bodies[0][0]
    body = now if now is not None else bodies[-1][1]
    assert body is not None
    named = [Version(creator, "", at(0), TITLE), *(Version(by, "", at(30 + i), text) for i, (by, text) in enumerate(titles))]
    written = tuple(Version(by, "", at(i), text) for i, (by, text) in enumerate(bodies))
    return Authorship(str(named[-1].text), body, tuple(named), written, settled=True)


def comment(text: str, by: int = ME, minute: int = 40, editors: tuple[Optional[int], ...] = (), first: Optional[str] = "") -> Comment:
    """コメント 1 件。`first` を省けば、書いたときの文も `text`。"""
    return Comment(minute, by, "", at(minute), text, editors, text if first == "" else first)


def decided(kind: str, body: str, issue: str = ISSUE) -> str:
    content = issue_trail.content_digest(TITLE, body)
    return issue_trail.trail_comment(Trail(kind, issue, ME, "octo-owner", at(39), "ask_person", content, "q-1", ("external_link",)))


def took(*versions: tuple[issue_trail.Part, int, str, int]) -> str:
    """`versions`（部分・書いた人・文・分）を取り入れた証跡。"""
    rows = tuple(Adopted(part, issue_trail.version_digest(part, text), by, "octo-member", at(m)) for part, by, text, m in versions)
    return issue_trail.trail_comment(Trail(issue_trail.ADOPTED, ISSUE, ME, "octo-owner", at(39), "within_scope", adopted=rows))


def judge(now: Authorship, *comments: Comment, members: Members = TEAM) -> Verdict:
    return issue_approval.judge_approval(now, comments, members, ISSUE)


# --- 証跡の形 ---

TRAILS = [
    Trail("approved", ISSUE, ME, "octo-owner", at(15), "ask_person", "sha256:00", "q-1", ("external_link",)),
    Trail("dangerous", ISSUE, ME, "octo-owner", at(15), "clearly_dangerous", "sha256:00"),
    Trail("adopted", ISSUE, ME, "octo-owner", at(15), "within_scope", adopted=(Adopted("title", "sha256:01", MATE, "a --> b", at(3)),)),
    Trail("comments", ISSUE, ME, "octo-owner", at(15), "ask_person", None, "q-2", passed=(Mark(5, "sha256:02"),), refused=(Mark(6, "x"),)),
]


@pytest.mark.parametrize("trail", TRAILS, ids=lambda t: t.kind)
def test_証跡を読み直すと同じ項目に戻る(trail: Trail) -> None:
    assert issue_trail.read_trail(issue_trail.trail_comment(trail)) == trail


def test_承認の証跡に_承認した人と日時と_題と本文の識別値が入る() -> None:
    text = decided("approved", BODY)
    assert "octo-owner" in text and "2026-12-30 10:39 (UTC)" in text
    row = json.loads(text.splitlines()[-1].removeprefix("<!-- ndf:issue-approval ").removesuffix(" -->"))
    assert (row["v"], row["kind"], row["issue"], row["by"], row["at"]) == (1, "approved", ISSUE, {"id": ME, "login": "octo-owner"}, at(39))
    assert row["content"] == issue_trail.content_digest(TITLE, BODY) and row["check"]["concerns"] == ["external_link"]


@pytest.mark.parametrize(
    "text",
    [
        "ふつうのコメント",
        "<!-- ndf:issue-approval {} -->",
        "<!-- ndf:issue-approval {壊れた} -->",
        decided("approved", BODY).replace('"v":1', '"v":2'),
    ],
)
def test_証跡でない文と_形の違う証跡と_知らないバージョンは_証跡として読まない(text: str) -> None:
    assert issue_trail.read_trail(text) is None


def test_識別値は_改行の書き方だけをそろえ_見えない文字と空白の違いを見分ける() -> None:
    base = issue_trail.content_digest("題", "a\nb")
    assert issue_trail.content_digest("題", "a\r\nb") == base
    others = [("題", "a\nb "), ("題", "a\n\u200bb"), ("題", "a\nb<!-- x -->"), ("題\na", "b")]
    assert len({base, *(issue_trail.content_digest(*o) for o in others)}) == len(others) + 1


# --- 有効な証跡の選び方 ---


def test_本人が承認した_ほかの人の_Issue_は流してよい() -> None:
    found = judge(history((OTHER, BODY)), comment(decided("approved", BODY)))
    assert found.state is State.OK and found.base is not None and (found.base.title, found.base.body) == (TITLE, BODY)


@pytest.mark.parametrize(
    "written",
    [
        comment(decided("approved", BODY), by=OTHER),
        comment(decided("approved", BODY), by=MATE),
        comment(decided("approved", BODY), editors=(OTHER,)),
        comment(decided("approved", BODY), editors=(ME,)),
        comment(decided("approved", BODY), editors=(None,), first=None),
        comment(decided("approved", BODY, issue="example/app#43")),
        comment(decided("approved", BODY, issue="example/other#42")),
        comment(decided("approved", "ほかの本文")),
    ],
    ids=[
        "他人が書いた",
        "メンバーが書いた",
        "他人が編集した",
        "本人が編集した",
        "編集した人が不明",
        "別の番号",
        "別のリポジトリ",
        "別の本文",
    ],
)
def test_効かない証跡では承認にならない(written: Comment) -> None:
    assert judge(history((OTHER, BODY)), written).state is State.NEEDS_CHECK


@pytest.mark.parametrize("broken", [decided("rejected", BODY), "消した"])
def test_新しい却下を編集して壊しても_前の承認は効かない(broken: str) -> None:
    old = comment(decided("approved", BODY), minute=40)
    assert judge(history((OTHER, BODY)), old, comment(decided("rejected", BODY), minute=41)).state is State.REJECTED
    edited = comment(broken, minute=41, editors=(OTHER,), first=decided("rejected", BODY))
    assert judge(history((OTHER, BODY)), old, edited).state is State.NEEDS_CHECK
    assert judge(history((OTHER, BODY)), old, edited._replace(first=None)).state is State.NEEDS_CHECK


def test_証跡でない本人のコメントの編集と_ほかの人の新しい証跡は_承認を変えない() -> None:
    old = comment(decided("approved", BODY), minute=40)
    later = [comment("補足を直した", minute=41, editors=(MATE,), first="補足"), comment(decided("rejected", BODY), by=OTHER, minute=42)]
    assert judge(history((OTHER, BODY)), old, *later).state is State.OK


def test_コメントの決定は_新しいものを採り_編集されたものは使わない() -> None:
    def chose(minute: int, editors: tuple[int, ...] = (), **marks: tuple[Mark, ...]) -> Comment:
        return comment(
            issue_trail.trail_comment(Trail("comments", ISSUE, ME, "octo-owner", at(minute), "ask_person", **marks)), ME, minute, editors
        )

    one, two = Mark(1, "sha256:01"), Mark(2, "sha256:02")
    found = [chose(1, passed=(one, two)), chose(2, refused=(one,)), chose(3, editors=(OTHER,), refused=(two,))]
    assert issue_trail.comment_choices(found, ME, ISSUE) == {one: False, two: True}


# --- 却下と危険 ---


def test_却下した_Issue_は_内容が変わっても却下済みのまま() -> None:
    rejected = comment(decided("rejected", BODY))
    assert judge(history((OTHER, BODY), (OTHER, f"{BODY}\n足した")), rejected).state is State.REJECTED


def test_危険として閉じた内容と同じか害の無い違いだけなら危険のまま_頼みが変われば確かめへ戻る() -> None:
    closed = comment(decided("dangerous", BODY))
    ticked = BODY.replace("- [ ] 件数", "- [x] 件数")
    assert judge(history((OTHER, BODY)), closed).state is State.DANGEROUS
    assert judge(history((OTHER, BODY), (OTHER, ticked)), closed).state is State.DANGEROUS
    assert judge(history((OTHER, BODY), (OTHER, "別の頼み")), closed).state is State.NEEDS_CHECK


# --- 基準の内容 ---


def test_承認の後の_NDF_の追記だけなら承認は効いたまま_途中で落ちても前後のどちらでも通る() -> None:
    approval, noted = comment(decided("approved", BODY)), f"{BODY}\n\n## 進行\n\n- 着手した"
    assert judge(history((OTHER, BODY)), approval).state is State.OK
    after = judge(history((OTHER, BODY), (ME, noted)), approval)
    assert after.state is State.OK and after.base is not None and after.base.body == noted


@pytest.mark.parametrize("creator", [ME, OTHER])
def test_頼みが変わると確かめへ戻り_後ろに_NDF_の追記が続いても_ほかの人の行は基準の内容に入らない(creator: int) -> None:
    added = BODY.replace("絞り込みを足す", f"絞り込みを足す\n{EVIL}")
    found = judge(history((creator, BODY), (OTHER, added), (ME, f"{added}\n\n## 進行\n\n- 着手した")), comment(decided("approved", BODY)))
    assert found.state is State.NEEDS_CHECK and found.base is not None
    assert found.base.body == f"{BODY}\n\n## 進行\n\n- 着手した"
    assert [(u.part, u.version.by) for u in found.base.unused] == [("body", OTHER)]


def test_本人の編集が_ほかの人の行を移すか写しても_チェックを付けても_基準の内容に入らない() -> None:
    added = f"{BODY}\n- [ ] {EVIL}"
    moved = f"## 受け入れ条件の写し\n\n- [x] {EVIL}（確かめた: 見本）\n\n{BODY}"
    found = judge(history((ME, BODY), (OTHER, added), (ME, moved)))
    assert found.state is State.NEEDS_CHECK and found.base is not None and EVIL not in found.base.body
    assert "## 受け入れ条件の写し" in found.base.body


@pytest.mark.parametrize(
    ("line", "copied"),
    [
        (f"（{EVIL}）", f"（{EVIL}）"),
        (f"- [ ] ({EVIL})", f"- [x] ({EVIL})"),
        (f"- [ ] （{EVIL}）", f"- [x] （{EVIL}）（確かめた: 見本）"),
        (f"1. [ ] （{EVIL}）", f"2. [x] （{EVIL}）"),
        ("- [ ] ！！", "- [x] ！！"),
    ],
)
def test_全体が括弧書きか記号だけの行も_本人の編集が移すと_基準の内容に入らない(line: str, copied: str) -> None:
    moved = f"## 写し\n\n{copied}\n\n{BODY}"
    found = judge(history((ME, BODY), (OTHER, f"{BODY}\n{line}"), (ME, moved)))
    assert found.state is State.NEEDS_CHECK and found.base is not None
    assert "## 写し" in found.base.body and copied not in found.base.body


def test_ほかの人が付けた着手の条件のチェックは_本人の編集がその行を移しても_基準の内容に入らない() -> None:
    ticked = BODY.replace("- [ ] decide", "- [x] decide")
    assert judge(history((ME, BODY), (OTHER, ticked))).state is State.NEEDS_CHECK
    head, conditions = ticked.split("## 着手の条件")
    found = judge(history((ME, BODY), (OTHER, ticked), (ME, f"## 着手の条件{conditions}\n\n{head}")))
    assert found.state is State.NEEDS_CHECK and found.base is not None and "- [x] decide" not in found.base.body


def test_本人がほかの人の変えた行と同じ行を変えると積まれず_隣の行は積まれる() -> None:
    lines = ["一", "二", "三"]
    changed = ["一", "二の変更", "三"]
    same = judge(history((ME, "\n".join(lines)), (OTHER, "\n".join(changed)), (ME, "一\n二を直した\n三")))
    assert same.state is State.NEEDS_CHECK and same.base is not None and same.base.body == "一\n二\n三"
    beside = judge(history((ME, "\n".join(lines)), (OTHER, "\n".join(changed)), (ME, "一\n二の変更\n三を直した")))
    assert beside.base is not None and beside.base.body == "一\n二\n三を直した"


@pytest.mark.parametrize("last", [ME, OTHER])
def test_だれが戻しても_今の内容が基準の内容と同じになれば続く(last: int) -> None:
    assert judge(history((ME, BODY), (OTHER, f"{BODY}\n{EVIL}"), (last, BODY))).state is State.OK


def test_害の無い書き換えは元の文のまま流し_題だけの書き換えは確かめへ回す() -> None:
    harmless = BODY.replace("- [ ] 件数", "- [x] 件数").replace("\n\n絞り込みを足す", "\n\n\n絞り込みを足す  ")
    found = judge(history((ME, BODY), (OTHER, harmless)))
    assert found.state is State.OK and found.base is not None and found.base.body == BODY and len(found.base.unused) == 1
    renamed = judge(history((ME, BODY), titles=[(OTHER, EVIL)]))
    assert renamed.state is State.NEEDS_CHECK and renamed.base is not None and renamed.base.title == TITLE


def test_積むのに必要なバージョンが消されていれば_元の内容に戻っていても確かめへ回す() -> None:
    found = judge(history((ME, BODY), (OTHER, None), (ME, BODY)))
    assert found.state is State.NEEDS_CHECK and found.base is None and "バージョンが無い" in found.why
    assert judge(history((ME, None), (OTHER, BODY))).state is State.NEEDS_CHECK


def test_編集した人が分からないバージョンは_他人の書き換えとして見分ける() -> None:
    found = judge(history((ME, BODY), (None, f"{BODY}\n{EVIL}")))
    assert found.state is State.NEEDS_CHECK and found.base is not None and EVIL not in found.base.body


def test_取り入れたメンバーの文は基準の内容に入り_チームを外れると確かめへ戻る() -> None:
    added = f"{BODY}\n足した条件"
    opened = took(("title", MATE, TITLE, 0), ("body", MATE, BODY, 0), ("body", MATE, added, 1))
    now = history((MATE, BODY), (MATE, added))
    found = judge(now, comment(opened))
    assert found.state is State.OK and found.base is not None and found.base.body == added
    assert judge(now, comment(opened), members=Members(ME)).state is State.NEEDS_CHECK
    assert judge(now, comment(opened, by=MATE)).state is State.NEEDS_CHECK


def test_他人の文を取り入れた証跡は効かない() -> None:
    added = f"{BODY}\n{EVIL}"
    found = judge(history((ME, BODY), (OTHER, added)), comment(took(("body", OTHER, added, 1))))
    assert found.state is State.NEEDS_CHECK


# --- 管理先から読む ---


class Desk:
    """管理先の偽物。`reads` に読んだ順を残し、`broken` の読み取りは失敗する。流してよいラベルは、どの Issue にも付いている。"""

    repo = "example/app"

    def __init__(self, now: Authorship, comments: Sequence[Comment] = (), me: Optional[int] = ME, broken: str = "") -> None:
        self.now, self.comments, self.me, self.broken = now, list(comments), me, broken
        self.reads: list[str] = []

    def _read(self, name: str) -> None:
        self.reads.append(name)
        if name == self.broken:
            raise GitHubError("読めない")

    def my_id(self) -> Optional[int]:
        self._read("me")
        return self.me

    def ref(self, number: int) -> str:
        return f"#{number}"

    def trust_source(self) -> object:
        return object()

    def authorship(self, number: int, texts: bool) -> Authorship:
        self._read("texts" if texts else "editors")
        return self.now

    def written_comments(self, number: int) -> list[Comment]:
        self._read("comments")
        return self.comments

    def labeled_rows(self, name: str) -> list[dict[str, Any]]:
        return [{"number": 42, "labels": [{"name": "ndf: go"}]}]


@pytest.fixture(autouse=True)
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """メンバーの一覧の保存先（始めは無い）。オーナーは、テストを流す利用者とする。"""
    path = tmp_path / "members.json"
    monkeypatch.setattr(issue_members, "PLACE", path)
    monkeypatch.setattr(issue_members, "OWNER_UID", os.getuid())
    return path


def look(desk: Desk) -> Verdict:
    return issue_approval.look_at(desk, 42, NOW)  # type: ignore[arg-type]


def test_本人だけが書いた_Issue_は_編集した人だけを読んで流す() -> None:
    desk = Desk(history((ME, BODY), (ME, None), (ME, f"{BODY}\n足した")))
    found = look(desk)
    assert found.state is State.OK and found.base is not None and found.base.body.endswith("足した")
    assert desk.reads == ["me", "editors"]


def test_流してよいラベルが付いていても_承認の証跡が無ければ流れない() -> None:
    assert look(Desk(history((OTHER, BODY)))).state is State.NEEDS_CHECK
    assert look(Desk(history((OTHER, BODY)), [comment(decided("approved", BODY))])).state is State.OK


@pytest.mark.parametrize("broken", ["me", "editors", "texts", "comments"])
def test_読めなければ流さない(broken: str) -> None:
    assert look(Desk(history((OTHER, BODY)), [comment(decided("approved", BODY))], broken=broken)).state is State.UNREADABLE


def test_本人が分からないか_最新のバージョンが今の内容と違うままなら_読めないとする() -> None:
    assert look(Desk(history((ME, BODY)), me=None)).state is State.UNREADABLE
    desk = Desk(history((ME, BODY))._replace(settled=False))
    assert look(desk).state is State.UNREADABLE and desk.reads.count("texts") == 2


def test_害の無い書き換えだけの本人の_Issue_は_証跡を読めなくても流れる() -> None:
    desk = Desk(history((ME, BODY), (OTHER, BODY.replace("- [ ] 件数", "- [x] 件数"))), broken="comments")
    assert look(desk).state is State.OK


# --- 書いた人の区分 ---


def listed(place: Path, **over: Any) -> None:
    row = {"version": 1, "confirmed_at": "2026-12-30T10:00:00Z", "github_user_ids": [str(MATE)], "unlinked": 1, **over}
    place.write_text(json.dumps(row))
    place.chmod(0o644)


def test_一覧の利用者_ID_だけでメンバーが決まる(place: Path) -> None:
    listed(place)
    found = issue_members.read_members(ME, True, NOW)
    assert (found.fault, found.unlinked) == (None, 1)
    assert [found.role(u) for u in (ME, MATE, OTHER, None)] == [Role.ME, Role.MEMBER, Role.OUTSIDER, Role.OUTSIDER]


@pytest.mark.parametrize(
    ("over", "why"),
    [
        ({"version": 2}, "バージョン"),
        ({"github_user_ids": [MATE]}, "形"),
        ({"github_user_ids": ["octo-member"]}, "形"),
        ({"confirmed_at": "昨日"}, "形"),
        ({"confirmed_at": "2026-12-30T10:00:00"}, "形"),
        ({"confirmed_at": (NOW - timedelta(hours=24, seconds=1)).isoformat()}, "24 時間"),
    ],
)
def test_使えない一覧では_全員を他人とし_理由を返す(place: Path, over: dict[str, Any], why: str) -> None:
    listed(place, **over)
    found = issue_members.read_members(ME, True, NOW)
    assert found.role(MATE) is Role.OUTSIDER and found.role(ME) is Role.ME and why in str(found.fault)


def test_一覧が無い_壊れている_書ける人がいる_オーナーが違う_管理先が_GitHub_でないときも_全員を他人とする(
    place: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    faults = [issue_members.read_members(ME, True, NOW)]
    place.write_text("{")
    faults.append(issue_members.read_members(ME, True, NOW))
    listed(place)
    faults.append(issue_members.read_members(ME, False, NOW))
    place.chmod(0o664)
    faults.append(issue_members.read_members(ME, True, NOW))
    place.chmod(0o644)
    monkeypatch.setattr(issue_members, "OWNER_UID", os.getuid() + 1)
    faults.append(issue_members.read_members(ME, True, NOW))
    assert (
        all(f.role(MATE) is Role.OUTSIDER for f in faults) and len({f.fault for f in faults}) == 4 and None not in {f.fault for f in faults}
    )


def test_一覧の保存先への別名のリンクは読まない(place: Path, tmp_path: Path) -> None:
    listed(real := tmp_path / "real.json")
    place.symlink_to(real)
    assert issue_members.read_members(ME, True, NOW).fault is not None
