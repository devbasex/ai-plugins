"""マージの前に、守りのファイルの変更と一覧から外れた人の文を本人へ聞き、取り入れた文を PR に載せる（#7683）。設定の守りの既定も確かめる。"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

import ndf
import pytest
from ask_forms import assert_headed
from ndf import contracts
from ndf.adapters.git import Git
from ndf.core import places
from ndf.domains.ask import brief, files, issue_ask, shape, store
from ndf.domains.run import (
    destination,
    issue_admission,
    issue_comment_admission,
    issue_comments,
    issue_gate,
    issue_guard,
    issue_members,
    step_settings,
    stops,
)
from ndf.domains.run.issue_history import Comment
from ndf.domains.run.issue_members import Members

from .conftest import git
from .test_issue_admission import ASK, MATE, ME, NAMES, OTHER, SAME, SCOPE
from .test_issue_comment_admission import RunTalk, run_talk, run_world  # noqa: F401
from .test_issue_gate import ADDED, BODY, MARKER, NUMBER, TITLE, World, _begun_before, _builds, world  # noqa: F401

CI_FILE = ".github/workflows/ci.yml"
WISH = "税込みの列も出す"


def _touch(world: World, path: str = CI_FILE, text: str = "on: push\n") -> None:  # noqa: F811
    """コードを書く AI が、`path` も変えるようにする。"""
    ask = world.outside.ask

    def also(prompt: str, worktree: Path, *args: Any, **rest: Any) -> Any:
        (worktree / path).parent.mkdir(parents=True, exist_ok=True)
        (worktree / path).write_text(text)
        return ask(prompt, worktree, *args, **rest)

    world.outside.ask = also  # type: ignore[method-assign]


def _answer(world: World, option: str) -> dict[str, Any]:  # noqa: F811
    """待っている 1 件の質問に、本人が回答する。返すのは、その質問。"""
    (asked,) = world.questions()
    assert contracts.schema_errors(asked, shape.SCHEMA) == []
    store.settle(places.resolve("ndf-ask", world.repo), asked["id"], files.ANSWERED, {"option": option, "note": None, "by": "human"})
    return asked


def _leave(monkeypatch: pytest.MonkeyPatch) -> None:
    """メンバーの一覧から、全員が外れる。"""
    monkeypatch.setattr(issue_members, "read_members", lambda me, *_: Members(me, frozenset()))


# --- 守りのファイル ---


@pytest.mark.parametrize(
    ("path", "is_guarded"),
    [
        (CI_FILE, True),
        (".NDF/project.json", True),
        ("app/.claude/settings.json", True),
        (".agents", True),
        ("app/AGENTS.md", True),
        ("CODEOWNERS", True),
        ("src/github/ci.py", False),
        ("docs/agents.txt", False),
    ],
)
def test_守りのファイルは_場所と名前だけで決める(path: str, is_guarded: bool) -> None:
    assert issue_guard.guarded_paths([path]) == ([path] if is_guarded else [])


def test_守りのファイルの差分は_マージ先が進んでも同じで_中身が変われば別になる(repo: Path) -> None:
    def write(text: str, path: str = CI_FILE) -> None:
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
        git(repo, "add", "-A")
        git(repo, "commit", "-m", "変える")

    lines = [f"{n}\n" for n in range(20)]
    write("".join(lines))
    git(repo, "checkout", "-b", "work")
    assert issue_guard.guarded_change(Git(repo), "main") is None
    write("".join([*lines, "足した\n"]))
    first = issue_guard.guarded_change(Git(repo), "main")
    assert first is not None and first.paths == (CI_FILE,) and "+足した" in first.text
    git(repo, "checkout", "main")
    write("".join(["前に足した\n", *lines]))
    git(repo, "checkout", "work")
    git(repo, "merge", "main", "-m", "マージする")
    moved = issue_guard.guarded_change(Git(repo), "main")
    write("".join(["前に足した\n", *lines, "変えた\n"]))
    changed = issue_guard.guarded_change(Git(repo), "main")
    assert moved is not None and changed is not None
    assert moved.digest == first.digest != changed.digest


@pytest.mark.parametrize("by_human", [False, True], ids=["ndf_run_がマージ", "人がマージ"])
def test_取り入れた文のある_Issue_が守りのファイルを変えると_承認までマージしない(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    by_human: bool,
) -> None:
    merged_by_hand: list[int] = []
    if by_human:
        monkeypatch.setattr(destination, "merges_by_human", lambda *_: True)
        monkeypatch.setattr(world.outside, "merged_by_human", lambda *_: bool(merged_by_hand), raising=False)
    world.board.write(MATE, ADDED)
    world.answer = SCOPE
    _touch(world)
    data = world.run()
    assert (data["status"], data["step"], world.stop()["kind"]) == ("stopped", "merge", stops.ISSUE_APPROVAL)
    world.run()  # もう一度実行しても、質問は 1 件のまま
    assert (world.outside.hub.sent, world.board.closed) == (0, False)
    merged_by_hand.append(1)
    (held,) = world.questions()
    assert_headed(
        brief.headed(held),
        "承認を待たずに取り入れて作った",
        "変更はマージされない",
        "守りのファイルの差分を、書かれた内容のままマージしてよいか",
    )
    asked = _answer(world, issue_ask.APPROVE)
    assert CI_FILE in str(asked["findings"]) and "on: push" in str(asked["evidence"]) and "octo-member" in str(asked["findings"])
    last = world.run()
    assert world.questions() == [] and world.asked() == 1  # 承認の後は、作り直さず、同じ差分を聞き直さない
    assert (last["status"], world.outside.hub.sent) == ("done", 0 if by_human else 1)


def test_守りのファイルの変更を却下すると_マージせず_聞き直さない(world: World) -> None:  # noqa: F811
    world.board.write(MATE, ADDED)
    world.answer = SCOPE
    _touch(world)
    world.run()
    _answer(world, issue_ask.REJECT)
    data = world.run()
    assert data["status"] == "stopped" and "却下" in data["reason"]
    assert (world.outside.hub.sent, world.questions()) == (0, [])


def test_聞いた後に守りのファイルが変われば_古い質問を取り下げて聞き直す(world: World) -> None:  # noqa: F811
    world.board.write(MATE, ADDED)
    world.answer = SCOPE
    _touch(world)
    tree = Path(world.run()["worktree"])
    (old,) = world.questions()
    (tree / CI_FILE).write_text("on: pull_request\n")
    git(tree, "commit", "-am", "変える")
    world.run()
    (new,) = world.questions()
    assert new["id"] != old["id"] and new[issue_ask.GUARD]["content"] != old[issue_ask.GUARD]["content"]
    assert world.outside.hub.sent == 0


@pytest.mark.parametrize(("creator", "path"), [(ME, CI_FILE), (MATE, "src/app.py")], ids=["取り入れた文が無い", "守りのファイルでない"])
def test_取り入れた文と守りのファイルのどちらかが無ければ_聞かずにマージする(world: World, creator: int, path: str) -> None:  # noqa: F811
    world.board.write(creator, BODY)
    world.answer = SCOPE
    _touch(world, path)
    asked: list[int] = []
    world.outside.hooks["ci"] = lambda: asked.append(len(world.questions()))
    assert world.run()["status"] == "done"
    assert (asked, world.questions(), world.outside.hub.sent) == ([0], [], 1)


def test_取り入れたコメントだけの_Issue_でも_守りのファイルを聞く(run_talk: RunTalk) -> None:  # noqa: F811
    run_talk.answer = SCOPE
    run_talk.say(MATE, WISH)
    _touch(run_talk.world)
    assert run_talk.world.run()["step"] == "merge"
    _answer(run_talk.world, issue_ask.APPROVE)
    assert (run_talk.world.run()["status"], run_talk.world.outside.hub.sent) == ("done", 1)


def test_守りが既定で_On_になる前から開発中のものは_守りのファイルを変えていても止まらない(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.board.write(MATE, BODY)
    _touch(world)
    _begun_before(world, monkeypatch)
    assert world.run()["status"] == "done"
    assert (world.checked, world.questions(), world.asked(), world.outside.hub.sent) == ([], [], 1, 1)


# --- 一覧から外れた人の文 ---


@pytest.mark.parametrize("place", ["作成", "本文", "題"])
def test_取り入れた後に書いた人が一覧から外れると_題と本文は承認へ戻る(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    place: str,
) -> None:
    world.board.write(MATE if place == "作成" else ME, BODY)
    if place != "作成":
        world.board.write(MATE, ADDED if place == "本文" else BODY, f"{TITLE}・{MARKER}" if place == "題" else TITLE)
    world.answer = SCOPE

    def leave() -> None:
        world.answer = ASK
        _leave(monkeypatch)

    world.outside.hooks["ci"] = leave
    data = world.run()
    assert (data["status"], data["step"], world.outside.hub.sent) == ("stopped", "merge", 0)
    world.approve()
    assert (world.run()["status"], world.outside.hub.sent) == ("done", 1)


def _stop_on_lost_comment(talk: RunTalk, monkeypatch: pytest.MonkeyPatch, change: Callable[[], None] = lambda: None) -> dict[str, Any]:
    """メンバーのコメントを取り入れて作った後、マージの直前に、書いた人が一覧から外れる。"""
    talk.answer = SCOPE
    talk.say(MATE, WISH)

    def leave() -> None:
        _leave(monkeypatch)
        change()

    talk.world.outside.hooks["ci"] = leave
    return talk.world.run()


@pytest.mark.parametrize("place", ["ci", "ask"], ids=["マージの直前", "次に_AI_へ渡す前"])
def test_外れた人のコメントを渡さないと決めると_コメントの無い材料で作り直してからマージする(
    run_talk: RunTalk,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    place: str,
) -> None:
    talk, outside = run_talk, run_talk.world.outside
    talk.answer = SCOPE
    talk.say(MATE, WISH)
    outside.failing = 1 if place == "ask" else 0
    outside.hooks[place] = lambda: _leave(monkeypatch)
    data = talk.world.run()
    assert (data["status"], data["step"]) == ("stopped", "merge" if place == "ci" else "check")
    talk.world.run()
    before, launched = len(outside.prompts), len(talk.launched)
    stopped = datetime.fromisoformat(talk.world.questions()[0]["asked_at"])
    asked = _answer(talk.world, issue_ask.PASS_NONE)
    assert WISH in str(asked["evidence"]) and "一覧から外れた" in str(asked["findings"])
    outside.hooks["ci"] = lambda: None
    assert talk.world.run()["status"] == "done"
    assert issue_admission.is_approved_since(talk.world.repo, NUMBER, stopped)
    again = outside.prompts[before:]
    assert (
        again
        and all(WISH not in prompt for prompt in again)
        and f"コメント {asked[issue_ask.COMMENTS][issue_ask.ROWS][0]['id']}" in again[0]
    )
    # 再び止まらず、作り直した後に 1 回だけマージし、確かめ直しもしない
    assert (outside.hub.sent, talk.world.questions(), len(talk.launched)) == (1, [], launched)
    assert talk.record()[issue_gate.ADOPTED_COMMENTS] == []


def test_外れた人のコメントを渡すと決めると_作り直さずにマージする(
    run_talk: RunTalk,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _stop_on_lost_comment(run_talk, monkeypatch)["status"] == "stopped"
    _answer(run_talk.world, issue_ask.PASS_ALL)
    assert run_talk.world.run()["status"] == "done"
    assert (run_talk.world.asked(), run_talk.world.outside.hub.sent) == (1, 1)


@pytest.mark.parametrize("is_deleted", [True, False], ids=["消えた", "文が変わった"])
def test_外れた人のコメントが残っていなければ_聞かずに外して作り直す(
    run_talk: RunTalk,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    is_deleted: bool,
) -> None:
    comments = run_talk.board.comments

    def change() -> None:
        if is_deleted:
            del comments[0]
        else:
            comments[0] = comments[0]._replace(text="別の頼み", editors=(MATE,))
            run_talk.answer = ASK

    monkeypatch.setattr(issue_comment_admission, "_ask_about_lost", lambda *_: pytest.fail("聞かずに外す"))
    data = _stop_on_lost_comment(run_talk, monkeypatch, change)
    assert (data["status"], run_talk.world.outside.hub.sent) == ("done", 1)
    (again,) = _builds(run_talk.world)
    assert WISH not in again and run_talk.record()[issue_gate.ADOPTED_COMMENTS] == []


# --- PR の本文 ---


def _pull_body(world: World) -> str:  # noqa: F811
    """今の PR の本文。"""
    return str(world.outside.updated[-1][2] if world.outside.updated else world.outside.bodies[-1])


def test_取り入れた文と使わなかった書き換えの_人と日時が_PR_の本文に載る(world: World) -> None:  # noqa: F811
    world.board.write(ME, BODY)
    world.board.write(MATE, ADDED, at=datetime(2026, 12, 2, 3, 4, tzinfo=UTC))
    world.answer = SCOPE

    def rewrite() -> None:
        world.answer = SAME
        world.board.write(OTHER, f"{ADDED}。", at=datetime(2026, 12, 5, 6, 7, tzinfo=UTC))

    world.outside.hooks["ask"] = rewrite
    assert world.run()["status"] == "done"
    body = _pull_body(world)
    adopted, unused = (next(line for line in body.splitlines() if day in line) for day in ("2026-12-02 03:04", "2026-12-05 06:07"))
    assert "octo-member" in adopted and "並べ替えを足す" in adopted  # 頼みは、確かめの AI の要約
    assert "octo-guest" in unused and "本文" in unused


def test_マージの直前に進めた書き換えも_マージした後に_PR_の本文へ載せる(world: World) -> None:  # noqa: F811
    world.board.write(ME, BODY)

    def rewrite() -> None:
        world.answer = SAME
        world.board.write(OTHER, ADDED)

    world.outside.hooks["ci"] = rewrite
    assert world.run()["status"] == "done"
    assert "octo-guest" not in world.outside.bodies[-1] and "octo-guest" in _pull_body(world)


def test_取り入れたコメントと_渡していないコメントの件数が載り_文は載らない(run_talk: RunTalk) -> None:  # noqa: F811
    run_talk.board.comments.append(Comment(400, OTHER, NAMES[OTHER], "2026-12-30T06:00:00Z", "他人の頼み", (None,), "他人の頼み"))
    run_talk.answer = SCOPE
    run_talk.say(MATE, WISH)
    assert run_talk.world.run()["status"] == "done"
    body = _pull_body(run_talk.world)
    assert "コメント 501" in body and "octo-member" in body
    assert "他人の頼み" not in body and WISH not in body
    assert f"{issue_comments.UNREADABLE} 1 件" in body


def test_ほかの人の文が無ければ_PR_の本文に何も足さない(world: World) -> None:  # noqa: F811
    world.board.write(ME, BODY)
    data = world.run()
    assert data["status"] == "done" and "コメント" not in world.outside.bodies[-1] and world.outside.updated == []


# --- 既定 ---


def _default_in_document(key: str) -> Optional[bool]:
    page = Path(ndf.__file__).parents[2] / "docs/contracts/ndf-settings.md"
    found = re.search(rf"^\| `{re.escape(key)}` \| `(\w+)` \|", page.read_text(encoding="utf-8"), re.M)
    return {"true": True, "false": False}[found[1]] if found else None


def test_何も書かなくても守りが効き_文書の既定値と一致する(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NDF_FEATURE_ISSUE_APPROVAL")
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    found = step_settings.opened(repo).resolve(issue_gate.FEATURE)
    assert (found.value, found.scope) == (True, "default")
    assert _default_in_document(issue_gate.FEATURE) is found.value
