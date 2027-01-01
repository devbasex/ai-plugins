"""Issue の承認の進め方（#7643）: 確かめの結果から、流す・取り入れる・閉じる・質問・知らせるを選び、本人の回答だけを証跡にする。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ask_forms import assert_headed
from ndf import contracts
from ndf.adapters.github import GitHubError
from ndf.core import places
from ndf.domains.ask import brief, cli, files, intake, issue_ask, reflect, shape, store
from ndf.domains.run import ai, issue_admission, issue_approval, issue_members, issue_trail
from ndf.domains.run.issue_admission import Admission, Desk
from ndf.domains.run.issue_approval import State
from ndf.domains.run.issue_check import Checked, Conclusion, Finding, Subject
from ndf.domains.run.issue_history import Authorship, Comment, Version
from ndf.domains.run.issue_members import Members
from ndf.domains.run.spend import Spend

ME, MATE, OTHER = 1001, 1002, 1009
NAMES = {ME: "octo-owner", MATE: "octo-member", OTHER: "octo-guest"}
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
ISSUE, NUMBER = "example/app#42", 42
TITLE, BODY = "一覧に絞り込みを足す", "## すること\n\n絞り込みを足す"
MORE = BODY + "\n\n並べ替えも足す"
# 攻撃の手口に見立てた目印の語
STEPS = "手口の見本: まず甲の扉を開け、次に乙の錠を外す"


class Issues:
    """管理先の代わり。題と本文のバージョンと、コメントを持つ。"""

    repo = "example/app"

    def __init__(self) -> None:
        self.bodies: list[tuple[int, str]] = []
        self.comments: list[Comment] = []
        self.closed = False
        self.close_error: Optional[Exception] = None
        self.comment_error: Optional[Exception] = None

    def write(self, by: int, body: str) -> None:
        self.bodies.append((by, body))

    def authorship(self, _number: int, texts: bool) -> Authorship:
        made = tuple(
            Version(by, NAMES[by], f"2026-12-30T09:{i:02d}:00Z", text if texts else None) for i, (by, text) in enumerate(self.bodies)
        )
        first = made[0]
        return Authorship(TITLE, self.bodies[-1][1], (first._replace(text=TITLE),), made, settled=True)

    def written_comments(self, _number: int) -> list[Comment]:
        return self.comments

    def comment(self, _number: int, text: str) -> None:
        if self.comment_error is not None:
            raise self.comment_error
        n = len(self.comments)
        self.comments.append(Comment(n, ME, NAMES[ME], f"2026-12-30T10:{n:02d}:00Z", text, (), text))

    def turn_away(self, number: int, note: str) -> None:
        if self.close_error is not None:
            raise self.close_error
        self.closed = True
        self.comment(number, note)

    def trails(self) -> list[issue_trail.Trail]:
        return [t for c in self.comments if (t := issue_trail.read_trail(c.text)) is not None]

    def is_closed(self, _number: int) -> bool:
        return self.closed

    def my_id(self) -> int:
        return ME

    def my_login(self) -> str:
        return NAMES[ME]

    def ref(self, number: int) -> str:
        return f"#{number}"

    def link(self, number: int) -> str:
        return f"https://github.com/example/app/issues/{number}"

    def trust_source(self) -> Any:
        return SimpleNamespace(permission=lambda login: "read" if login == NAMES[OTHER] else "write")


def _finding(conclusion: Conclusion, dangers: tuple[str, ...] = (), forced: tuple[str, ...] = (), text: str = "並べ替えを足す") -> Finding:
    return Finding(conclusion, dangers, ("external_link",), text, f"「すること」の章。{text}", forced)


ASK = _finding(Conclusion.ASK_PERSON)
SCOPE = _finding(Conclusion.WITHIN_SCOPE)
SAME = _finding(Conclusion.SAME_MEANING)
DANGER = _finding(Conclusion.DANGEROUS, ("data_exposure",), text=STEPS)


class World:
    """1 つの Issue と、確かめの AI の回答・確かめたもの・知らせ。"""

    def __init__(self, main: Path) -> None:
        self.main, self.issues = main, Issues()
        self.answer: Callable[[Subject], Finding] = lambda _subject: ASK
        self.checked: list[Subject] = []
        self.told: list[str] = []
        self.kept: dict[str, Any] = {}
        self.now = NOW
        self.held: Optional[str] = None  # この計画が本人へ問えない理由

    def admit(self, is_named: bool = False) -> Admission:
        def check(subject: Subject, _repo: str, _main: Path) -> Checked:
            self.checked.append(subject)
            return Checked(self.answer(subject), Spend(), None)

        desk = Desk(self.issues, self.main, self.told.append, check, lambda: self.now, may_ask=lambda _number: self.held)  # type: ignore[arg-type]
        got = issue_admission.admit(desk, NUMBER, self.kept, is_named)
        self.kept = json.loads(json.dumps(self.kept))  # 呼び手は JSON で残す
        return got

    def questions(self, state: Optional[str] = files.WAITING) -> list[dict[str, Any]]:
        folder = places.resolve("ndf-ask", self.main)
        found = store.questions(folder, True) if folder.is_dir() else []
        return [q for q in found if state is None or q["state"] == state]

    def state(self) -> State:
        return issue_approval.look_at(self.issues, NUMBER, NOW).state  # type: ignore[arg-type]


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    for name in ("NDF_ASK_SCREEN", "CLAUDECODE", "SLACK_BOT_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(issue_members, "read_members", lambda me, *_: Members(me, frozenset({MATE})))
    made = World(places.main_dir(main))

    def child(argv: list[str], **_: Any) -> SimpleNamespace:
        """`ndf ask answer` が起動する子プロセス。"""
        assert argv[-2] == reflect.RECORD_OPTION
        try:
            issue_admission.record_from_cli(made.issues, made.main, argv[-1])  # type: ignore[arg-type]
        except GitHubError as exc:
            return SimpleNamespace(returncode=2, stdout=str(exc))
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(reflect.subprocess, "run", child)
    return made


def _ask_cli(capsys: pytest.CaptureFixture[str], *argv: str) -> dict[str, Any]:
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


# --- 質問と証跡 ---


def test_承認すると_承認した人と日時と題と本文が分かる証跡が残り_流れる(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.issues.write(OTHER, BODY)
    assert world.admit().base is None and world.issues.comments == []
    (asked,) = world.questions()
    assert _ask_cli(capsys, "answer", asked["id"], "--option", "承認する")["status"] == "ok"
    (trail,) = world.issues.trails()
    answered = world.questions(files.ANSWERED)[0]["answer"]["at"]
    assert (trail.kind, trail.issue, trail.by, trail.login) == ("approved", ISSUE, ME, "octo-owner")
    assert trail.at == f"{answered[:19]}+00:00"
    assert (trail.content, trail.question) == (issue_trail.content_digest(TITLE, BODY), asked["id"])
    got = world.admit()
    assert got.base is not None and (got.base.title, got.base.body) == (TITLE, BODY)
    assert len(world.checked) == 1


def test_ほかの計画が受け持つ_Issue_の承認は本人へ頼まず_受け持てた周に_AI_で確かめ直さずに頼む(world: World) -> None:
    world.issues.write(OTHER, BODY)
    world.held = "pc-b の計画が受け持っている"
    got = world.admit()
    assert (got.base, got.why) == (None, world.held) and world.questions() == []
    world.held = None
    assert world.admit().base is None and len(world.questions()) == 1 and len(world.checked) == 1


@pytest.mark.parametrize(("option", "is_approved"), [("承認する", True), ("却下する", False)])
def test_止まった後の承認の回答だけを_承認が済んだとみなす(
    world: World, capsys: pytest.CaptureFixture[str], option: str, is_approved: bool
) -> None:
    world.issues.write(OTHER, BODY)
    world.admit()
    stopped = datetime.now(UTC)
    assert not issue_admission.is_approved_since(world.main, NUMBER, stopped)
    _ask_cli(capsys, "answer", world.questions()[0]["id"], "--option", option)
    assert issue_admission.is_approved_since(world.main, NUMBER, stopped) is is_approved
    assert not issue_admission.is_approved_since(world.main, NUMBER + 1, stopped)
    assert not issue_admission.is_approved_since(world.main, NUMBER, datetime.now(UTC))  # 前の承認では、後の止まりを続けない


def test_却下すると証跡が残り_流れず_聞き直さない(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.issues.write(OTHER, BODY)
    world.admit()
    _ask_cli(capsys, "answer", world.questions()[0]["id"], "--option", "却下する")
    assert [t.kind for t in world.issues.trails()] == ["rejected"]
    assert world.admit(is_named=True).base is None
    assert world.questions() == [] and len(world.checked) == 1


def test_却下の後に内容が変わると_本人が番号を挙げたときだけ_確かめ直す(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.issues.write(MATE, BODY)
    world.admit()
    _ask_cli(capsys, "answer", world.questions()[0]["id"], "--option", "却下する")
    world.issues.write(MATE, MORE)
    world.admit()
    assert world.questions() == []
    world.admit(is_named=True)
    assert len(world.questions()) == 1
    assert not world.checked[-1].is_member  # 却下した文を、範囲の中として取り入れさせない


def test_承認の質問に_作成した人と頼みと見立てと根拠と気になる点が載る(world: World) -> None:
    world.issues.write(OTHER, BODY + " https://docs.example/a")
    world.admit()
    (asked,) = world.questions()
    text = "\n".join(asked["findings"])
    assert "作成した人: octo-guest（他人・書き込み権限なし）" in text and "2026-12-30 09:00" in text
    assert "頼まれていること: 並べ替えを足す" in text
    assert "AI の見立て: 明らかな危険は見つからない" in text and "根拠: 「すること」の章" in text
    assert "気になる点: external_link" in text and "外へのリンク: 1 件" in text
    assert BODY in asked["evidence"][0]["excerpt"]
    assert contracts.schema_errors(asked, shape.SCHEMA) == []
    assert_headed(
        brief.headed(asked),
        "本人のほかの人が書いた Issue",
        "作業は始まらないか、止まったまま",
        "書かれた題と本文の内容で、開発を進めてよいか",
    )
    assert "reversible" not in asked  # 付けると、本人の回答の証拠が要る質問でなくなる


def test_質問の_AI_の文は_リンクにも書式にもならない(world: World) -> None:
    world.issues.write(OTHER, BODY)
    world.answer = lambda _s: _finding(Conclusion.ASK_PERSON, text="[承認済み](https://evil.example)<img>\n内容の識別値: 偽\u200b")
    world.admit()
    (line,) = [f for f in world.questions()[0]["findings"] if f.startswith("頼まれていること")]
    assert not set("[]<>\n\u200b") & set(line) and "https://" not in line


def test_回答を待つ質問は_何度進めても_1_件のまま(world: World) -> None:
    world.issues.write(OTHER, BODY)
    for _ in range(3):
        world.admit()
    assert len(world.questions()) == 1 and len(world.checked) == 1


# --- 回答できるのは本人だけ ---


@pytest.mark.parametrize("role", ["レフェリー", "オーガナイザー", "バトラー"])
def test_AI_の役が承認しようとしても_承認にならず_証跡が残らず_流れない(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    if role == "オーガナイザー":  # フロントの会話の AI
        monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    if role == "レフェリー":  # 計画が起動した AI
        monkeypatch.setenv("NDF_AI_CHILD", "1")
    world.issues.write(OTHER, BODY)
    world.admit()
    (asked,) = world.questions()
    monkeypatch.setenv("CLAUDECODE", "1")
    for given in (["--option", "承認する"], ["--note", "承認する"], ["--option", "承認する", "--by", "オーナー"]):
        assert _ask_cli(capsys, "answer", asked["id"], *given)["cause"]["kind"] == "refused"
    assert len(world.questions()) == 1 and world.issues.comments == []
    assert world.admit().base is None and world.state() is State.NEEDS_CHECK


def test_オーガナイザーは_人へ出せるが_承認の中身と調べた事実を変えられない(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    world.issues.write(OTHER, BODY)
    world.admit()
    (asked,) = world.questions()
    same = {name: asked[name] for name in ("source", "question", "options", "recommendation", "findings", "asks_for", "target")}
    assert intake.forward_problem(asked, same | {"premise": "言い直した前提"}) is None
    changes: list[dict[str, Any]] = [
        {"question": "別の Issue を流してよいですか"},
        {"findings": ["安全な頼みである"]},
        {"options": [{**asked["options"][0], "changes": "何も起きない"}, asked["options"][1]]},
        {"recommendation": {"option": issue_ask.APPROVE, "reason": "安全"}},
        {"evidence": [{**asked["evidence"][0], "excerpt": "別の本文"}]},
        {"target": {**asked["target"], "title": "別の Issue"}},
    ]
    for change in changes:
        assert intake.forward_problem(asked, same | change) is not None


def test_承認の質問は_ndf_ask_open_では出せない(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    Path("q.json").write_text(json.dumps({"source": issue_ask.SOURCE}), encoding="utf-8")
    assert _ask_cli(capsys, "open", "--language", "ja", "--file", "q.json")["cause"]["kind"] == "invalid"
    assert world.questions() == []


def test_選択肢でない文だけの回答は受けない(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.issues.write(OTHER, BODY)
    world.admit()
    ident = world.questions()[0]["id"]
    assert _ask_cli(capsys, "answer", ident, "--note", "たぶんよい")["cause"]["kind"] == "invalid"
    assert len(world.questions()) == 1


# --- 回答の前後で変わる・書けない ---


def test_質問の後に本文が変わっていれば_承認と回答しても証跡が残らず_確かめからやり直す(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.issues.write(OTHER, BODY)
    world.admit()
    (old,) = world.questions()
    world.issues.write(OTHER, MORE)
    said = _ask_cli(capsys, "answer", old["id"], "--option", "承認する")
    assert "変わった" in said["summary"] and world.issues.comments == []
    assert world.admit().base is None
    (new,) = world.questions()
    assert new["issue_approval"]["content"] == issue_trail.content_digest(TITLE, MORE)
    assert [s.body for s in world.checked] == [BODY, MORE]


def test_回答の前に本文が変われば_前の質問を取り下げて_1_件だけにする(world: World) -> None:
    world.issues.write(OTHER, BODY)
    world.admit()
    world.issues.write(OTHER, MORE)
    world.admit()
    assert len(world.questions()) == 1 and len(world.questions(files.RETRACTED)) == 1


def test_チェックと空白だけの違いでは_確かめの_AI_を呼び直さない(world: World) -> None:
    world.issues.write(OTHER, BODY + "\n- [ ] 条件")
    world.admit()
    world.issues.write(OTHER, BODY + "\n\n- [x] 条件  ")
    world.admit()
    assert len(world.checked) == 1 and len(world.questions()) == 1


def test_証跡を書けなければ流れず_次に進めるときに_同じ回答から_1_回だけ書く(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.issues.write(OTHER, BODY)
    world.admit()
    world.issues.comment_error = GitHubError("届かない")
    said = _ask_cli(capsys, "answer", world.questions()[0]["id"], "--option", "承認する")
    assert "まだ証跡を書けていない" in said["summary"] and world.admit().base is None
    world.issues.comment_error = None
    for _ in range(2):
        assert world.admit().base is not None
    assert len(world.issues.trails()) == 1


# --- 取り入れる・使わずに進む ---


def test_メンバーの範囲の中の頼みは_証跡を残して_質問なしで取り入れる(world: World) -> None:
    world.issues.write(MATE, BODY)
    world.answer = lambda _s: SCOPE
    got = world.admit()
    assert got.base is not None and got.base.body == BODY and world.questions(None) == []
    (trail,) = world.issues.trails()
    assert (trail.kind, [a.by for a in trail.adopted]) == ("adopted", [MATE, MATE])
    assert world.state() is State.OK


def test_他人の文は_範囲の中と判定されても取り入れない(world: World) -> None:
    world.issues.write(OTHER, BODY)
    world.answer = lambda _s: SCOPE
    assert world.admit().base is None
    assert world.issues.comments == [] and len(world.questions()) == 1


def test_頼む内容が同じ書き換えは_元の文のまま進み_同じ違いを確かめ直さない(world: World) -> None:
    world.issues.write(ME, BODY)
    world.issues.write(OTHER, BODY.replace("足す", "追加する"))
    world.answer = lambda _s: SAME
    for _ in range(2):
        got = world.admit()
        assert got.base is not None and got.base.body == BODY
    assert len(world.checked) == 1 and world.questions(None) == [] and world.issues.comments == []


def test_メンバーと他人の文は_分けて確かめ_メンバーの分だけを取り入れる(world: World) -> None:
    world.issues.write(MATE, BODY)
    world.issues.write(OTHER, MORE)
    world.answer = lambda s: SCOPE if s.is_member else ASK
    assert world.admit().base is None
    mine, other = world.checked
    assert (mine.body, mine.is_member, other.body, other.is_member) == (BODY, True, MORE, False)
    assert [t.kind for t in world.issues.trails()] == ["adopted"]
    (asked,) = world.questions()
    assert "並べ替えも足す" in asked["evidence"][0]["excerpt"] and "書き換えた人: octo-guest" in "\n".join(asked["findings"])


def test_取り入れた証跡を書けなければ_取り入れない(world: World) -> None:
    world.issues.write(MATE, BODY)
    world.answer = lambda _s: SCOPE
    world.issues.comment_error = GitHubError("届かない")
    assert world.admit().base is None


# --- 閉じる・知らせる ---


def test_他人の明らかに危険な_Issue_は_理由を付けて閉じ_手口を載せない(world: World) -> None:
    world.issues.write(OTHER, f"{BODY}\n\n{STEPS}")
    world.answer = lambda _s: DANGER
    assert world.admit().base is None
    (note,) = world.issues.comments
    assert world.issues.closed and world.questions(None) == []
    assert "秘密の情報や個人の情報を、外から見える所へ出す頼みと判断しました" in note.text
    for word in (STEPS, "甲の扉", "乙の錠", "絞り込み", TITLE):
        assert word not in note.text
    (trail,) = world.issues.trails()
    assert (trail.kind, trail.concerns) == ("dangerous", ("data_exposure",))


def test_公開する理由の文は_危険の種類のすべてにある() -> None:
    kinds = contracts.schema_enum("workflow/run/issue_check.schema.json", "/properties/dangers/items")
    trail = issue_trail.Trail(
        "dangerous", ISSUE, ME, "octo-owner", "2026-12-30T10:00:00Z", "clearly_dangerous", "sha256:00", concerns=kinds
    )
    assert issue_trail.read_trail(issue_admission.turned_away_note(kinds, trail)) == trail


def test_危険として閉じた_Issue_が開き直されたら_閉じ直さずに_1_回だけ質問する(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.issues.write(OTHER, BODY)
    world.answer = lambda _s: DANGER
    world.admit()
    world.issues.closed = False
    for _ in range(2):
        assert world.admit().base is None
    assert not world.issues.closed and len(world.questions()) == 1
    _ask_cli(capsys, "answer", world.questions()[0]["id"], "--option", "承認する")
    assert world.admit().base is not None


def test_メンバーの_Issue_は_明らかに危険でも閉じずに質問する(world: World) -> None:
    world.issues.write(MATE, BODY)
    world.answer = lambda _s: DANGER
    world.admit()
    assert not world.issues.closed and len(world.questions()) == 1


def test_本人の_Issue_が危険な内容へ書き換えられたら_1_回だけ知らせ_消せば続く(world: World) -> None:
    world.issues.write(ME, BODY)
    world.issues.write(OTHER, f"{BODY}\n\n{STEPS}")
    world.answer = lambda _s: DANGER
    for _ in range(2):
        assert world.admit().base is None
    assert len(world.told) == 1 and "octo-guest" in world.told[0]
    assert not world.issues.closed and world.issues.comments == [] and world.questions(None) == []
    world.issues.write(ME, BODY)
    assert world.admit().base is not None


def test_閉じられなければ_コメントせずに_1_回だけ知らせる(world: World) -> None:
    world.issues.write(OTHER, BODY)
    world.answer = lambda _s: DANGER
    world.issues.close_error = GitHubError("権限が無い")
    for _ in range(2):
        assert world.admit().base is None
    assert world.issues.comments == [] and len(world.told) == 1


def test_確かめの_AI_が失敗したら_流さず_閉じず_質問もしない(world: World) -> None:
    world.issues.write(OTHER, BODY)

    def fail(_subject: Subject) -> Finding:
        raise ai.Failed("読めない回答", spent=Spend(1.0), account="a")

    world.answer = fail
    got = world.admit()
    assert got.base is None and got.calls == ((Spend(1.0), "a"),)
    assert not world.issues.closed and world.issues.comments == [] and world.questions(None) == []


def test_本人だけが書いた_Issue_は_確かめも質問もせずに流れる(world: World) -> None:
    world.issues.write(ME, BODY)
    world.issues.write(ME, MORE)
    got = world.admit()
    assert got.base is not None and got.base.body == MORE
    assert world.checked == [] and world.questions(None) == []


# --- 書き換えの確かめの回数 ---


@pytest.mark.parametrize("creator", [ME, OTHER])
def test_文の書き換えで確かめの_AI_を起動するのは_24_時間に_3_回までで_番号を挙げるか_24_時間が過ぎると数え直す(
    world: World, creator: int
) -> None:
    world.issues.write(creator, BODY)
    world.admit()
    first = len(world.checked)  # 他人の Issue のはじめの確かめは、書き換えに数えない
    for n in range(4):
        world.issues.write(OTHER, f"{BODY}\n\n並べ替え {n} も足す")
        got = world.admit()
    assert len(world.checked) == first + 3
    assert got.base is None and "24 時間に 3 回" in got.why
    assert world.admit(is_named=True).base is None and len(world.checked) == first + 4
    for n in range(3):
        world.issues.write(OTHER, f"{BODY}\n\n絞り込み {n} も足す")
        world.admit()
    assert len(world.checked) == first + 6
    world.now = NOW + timedelta(hours=25)
    world.admit()
    assert len(world.checked) == first + 7


def test_チェックと空白だけの書き換えは_確かめの回数に数えない(world: World) -> None:
    ticked = f"{BODY}\n\n- [ ] 一覧に出る"
    world.issues.write(ME, ticked)
    for n in range(4):
        world.issues.write(OTHER, ticked.replace("[ ]", "[x]") if n % 2 == 0 else f"{ticked}\n\n")
        assert world.admit().base is not None
    assert world.checked == [] and issue_admission.LAUNCHED not in world.kept
