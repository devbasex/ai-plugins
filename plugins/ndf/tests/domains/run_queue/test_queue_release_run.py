"""`ndf supervisor` が起動した版上げを追う（#6010）: 承認待ちなら人に質問し、失敗なら知らせ、人の承認を版上げの PR へ渡す。"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import causes
from ndf.domains.queue import history, judge_materials, notices, plan, release_run, settle_release, shape, starts, status, wait
from ndf.domains.queue import world as world_mod
from ndf.domains.run import on_github
from strategy_fixture import section

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む

PULL = "https://github.com/o/r/pull/19"
APPROVAL = {"version": "12.2.1", "what": "本番へのリリース", "pr": PULL, "head": "abc", "risks": ["無し"]}


def _material(item: dict) -> dict:
    """承認の行の材料。窓口が足したリンク（links）は版上げの PR を先頭に持つ（#6487）。"""
    assert item["approval"]["links"][0] == {"kind": "pr", "url": PULL, "title": "PR #19"}
    return {k: v for k, v in item["approval"].items() if k != "links"}


WAITING = {"state": "waiting", "approval": APPROVAL}
SPLIT = judge_materials.repo_rules({"phase": "production", "branch_strategy": section("web-develop")}, "develop")


class Releasing(Fake):
    """決まり `rules` のリポジトリ。起動した版上げは `results` を順に返して終わる（空なら動き続ける）。"""

    def __init__(self, answers: list[dict[str, Any]], results: list[dict[str, Any]], rules: Optional[dict[str, Any]] = None):
        super().__init__(answers)
        self.results, self.rules = list(results), SPLIT if rules is None else rules
        self.active = False
        self.merged: set[int] = set()  # マージ済みの PR
        self.left: list[str] = []  # 出した版上げの残りの工程
        self.busy = False  # ほかが版上げのロックを持っているか（#6648）
        self.pending = True  # 出していない変更があるか（#6648）
        self.asked = "abc"  # 承認を待つ記録の先頭（#7740）

    def pull_merged(self, main: str, number: int) -> bool:
        return number in self.merged

    def release_left(self, main: str) -> list[str]:
        return list(self.left)

    def release_busy(self, main: str) -> bool:
        return self.busy

    def asked_release_head(self, main: str) -> str:
        return self.asked

    def release_pending(self, main: str) -> bool:
        return self.pending

    def release(self, main: str, level: str, approve: bool = False, by: Optional[str] = None) -> None:
        super().release(main, level, approve, by)
        self.active = True

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        return {**super().materials(main, entry, looked, wishes), "rules": self.rules}

    def releasing(self, main: str) -> bool:
        return self.active and not self.results

    def release_result(self, main: str) -> dict[str, Any]:
        self.active = False
        got = dict(self.results.pop(0))
        if got["state"] == "waiting":
            self.asked = got["approval"]["head"]  # 承認を求めた版上げは、記録に先頭を残す
        return got

    def released(self) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == "release"]


def _items(state: dict[str, Any], monkeypatch: pytest.MonkeyPatch, folder: Path) -> list[dict[str, Any]]:
    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    return [i for i in status.state_result("queue", folder, None)["items"] if i["kind"] == "release"]


def test_版上げの_PR_の承認待ちを人に質問し_PR_を挙げた承認だけを_approve_で渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    yes = answer(release="patch", release_answered=True)
    world = Releasing([answer(release="patch"), yes, yes], [WAITING])
    plan.turn(tmp_path, world, [MAIN])
    assert world.released() == [("release", "patch")]  # PR で承認を問うので、起動の前には問わない
    state = _turn_with_wish(tmp_path, world, "#1 を先に")  # 関係の無い要望を、AI が承認と読み違えた
    entry = state["repos"][MAIN]
    assert entry["release_run"]["state"] == "waiting" and world.released() == [("release", "patch")]
    assert PULL in state["judgments"][-1]["errors"][-1]
    (item,) = _items(state, monkeypatch, tmp_path)
    assert (item["name"], item["result"], _material(item)) == ("patch", "asking", APPROVAL)
    assert "--approve release --head" in item["reason"]  # 決まった形の回答のコマンドを添える（#6399）
    assert status.release_outlook(state, MAIN)["state"] == "asking"
    assert [kind for kind, text in world.notices if PULL in text] == ["approval"]  # 1 回だけ知らせる
    assert wait.wait_result("queue", wait.Seen(state, [], 0, 0, wait.EVENT))["metrics"]["asking"] == 1
    state = _turn_with_wish(tmp_path, world, "#19 を承認する")
    assert world.released() == [("release", "patch"), ("release", "patch", "approve")]
    assert state["repos"][MAIN]["release_run"] == {
        "level": "patch",
        "state": "running",
        "reason": None,
        "approved_head": "abc",
        "answered_by": None,
    }


def test_7133_PR_を作らないリリースの承認待ちは_止まりにせず_バージョンとコミットを挙げて問う(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = "a" * 40
    commit = f"https://github.com/o/r/commit/{head}"
    # `pulls` は含む PR で、承認の対象ではない
    approval = {**APPROVAL, "pr": "", "head": head, "commit": commit, "pulls": ["https://github.com/o/r/pull/5"]}
    yes = answer(release="patch", release_answered=True)
    world = Releasing([answer(release="patch"), yes, yes], [{"state": "waiting", "approval": approval}])
    monkeypatch.setattr(world, "approval_unready", world_mod.World(1).approval_unready)  # 問えるかの判定は本物で確かめる
    plan.turn(tmp_path, world, [MAIN])
    state = _turn_with_wish(tmp_path, world, "#5 を先に")  # 含む PR を挙げても、承認にしない
    assert "人の要望がバージョン 12.2.1 を挙げていない" in state["judgments"][-1]["errors"][-1]
    (item,) = _items(state, monkeypatch, tmp_path)
    assert (item["result"], item["version"]) == ("asking", "12.2.1")
    assert "12.2.1" in item["reason"] and commit in item["reason"] and "版上げの PR" not in item["reason"]
    assert f"--approve release --head {head}" in item["reason"]
    assert [(link["kind"], link["url"]) for link in item["approval"]["links"]] == [("diff", commit), ("ci", f"{commit}/checks")]
    assert [kind for kind, text in world.notices if commit in text] == ["approval"]
    _turn_with_wish(tmp_path, world, "12.2.1 を承認する")
    assert world.released() == [("release", "patch"), ("release", "patch", "approve")]


OPEN = judge_materials.repo_rules({"phase": "initial", "branch_strategy": section("plugin")}, "main")
ASKING = "patch で出す。承認はオーナーに求める"


def test_7037_承認を求める要望は_設定が不要でも_版上げの前に求めを残し_承認の行を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert OPEN["approval"]["production"] is False
    world = Releasing([answer(), answer(release="patch", release_answered=True, release_approval=True), answer()], [WAITING], OPEN)
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, ASKING)
    state = _turn_with_wish(tmp_path, world, "#1 を先に")  # 起動した版上げの結果は次の周で読む
    kinds = [c for c in world.calls if c[0] in ("require_release_approval", "release")]
    assert kinds == [("require_release_approval",), ("release", "patch")]
    (item,) = _items(state, monkeypatch, tmp_path)
    assert (item["name"], item["result"]) == ("patch", "asking")


def test_7037_承認の求めを残せなければ_版上げを起動せず_理由を返す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    said = answer(release="patch", release_answered=True, release_approval=True)
    world = Releasing([answer(), said, answer(release="patch")], [], OPEN)

    def broken(_main: str) -> None:
        raise OSError("書けない")

    monkeypatch.setattr(world, "require_release_approval", broken)
    plan.turn(tmp_path, world, [MAIN])
    state = _turn_with_wish(tmp_path, world, ASKING)
    assert "書けない" in state["judgments"][-1]["errors"][-1]
    _turn_with_wish(tmp_path, world, "#1 を先に")  # 後の判断が自動の patch を選んでも、人が出すと回答するまで出さない
    assert world.released() == []


def test_7037_もう動いている版上げに届いた承認の求めは_止められないことがあると返す(tmp_path: Path) -> None:
    world = Releasing([answer(release="patch"), answer(release_approval=True)], [], OPEN)
    plan.turn(tmp_path, world, [MAIN])
    state = _turn_with_wish(tmp_path, world, ASKING)
    assert ("require_release_approval",) in world.calls  # 承認の確認の前なら、動いている版上げもこれを読んで止まる
    assert "もう動いている" in state["judgments"][-1]["errors"][-1]


@pytest.mark.parametrize("wish", ["12.2.1 はまだ出さない", f"{PULL} はまだ出さない"])
def test_まだ出さないと回答した版上げの_PR_は待つのをやめ_続きを起動しない(tmp_path: Path, wish: str) -> None:
    world = Releasing([answer(release="patch"), answer(release_answered=True)], [WAITING])
    plan.turn(tmp_path, world, [MAIN])
    entry = _turn_with_wish(tmp_path, world, wish)["repos"][MAIN]
    assert (entry["release_run"], entry["release"]) == (None, None)
    assert world.released() == [("release", "patch")]


def test_承認の後に先頭が変わればもう一度質問し_失敗すれば理由を知らせる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    moved = {"state": "waiting", "approval": {**APPROVAL, "head": "def", "reask": "先頭が変わった"}}
    failed = {"state": "failed", "reason": "#19 の CI が通らない（failed）: glossary-check"}
    yes = answer(release="patch", release_answered=True)
    world = Releasing([answer(release="patch"), yes, yes, answer()], [WAITING])
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "12.2.1 を承認する")
    world.results = [moved]
    _turn_with_wish(tmp_path, world, "#19 を承認する")
    assert [kind for kind, text in world.notices if PULL in text] == ["approval", "approval"]
    world.results = [failed]
    state = _turn_with_wish(tmp_path, world, "#1 を先に")
    (item,) = _items(state, monkeypatch, tmp_path)
    assert (item["result"], item["reason"]) == ("stuck", failed["reason"])
    assert status.release_outlook(state, MAIN)["state"] == "failed"
    assert [text for kind, text in world.notices if kind == "release_failed"] == [
        f"patch の版上げ（ndf run --release）が失敗した: {failed['reason']}"
    ]
    event = next(e for e in state["events"] if e["kind"] == "stuck")
    assert (event["name"], wait._item(event)["kind"]) == ("patch", "release")  # `--wait` もすぐに戻る
    assert len(world.released()) == 3  # 失敗した版上げを、判断を待たずに起動し直さない


def test_版上げが動いている間は_2_本目の版上げを起動せず_終わったら起動する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([answer(queue=[1, 2], release="patch")], concurrency=2)
    monkeypatch.setattr(world, "releasing", lambda main: True)
    state = plan.turn(tmp_path, world, [MAIN])
    assert not any(c[0] == "release" for c in world.calls)
    assert state["repos"][MAIN]["release"] == "patch"  # 判断は残り、動いている版上げが終わってから起動する
    monkeypatch.setattr(world, "releasing", lambda main: False)
    world.states[1] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert ("release", "patch") in world.calls
    assert state["repos"][MAIN]["release"] is None


LOCK_FAILED = {"state": "failed", "reason": "このマシンの別のプロセスが版上げを進めている"}


def test_手で打った版上げが承認ゲートで止まれば_ロックの失敗で上書きせず_承認の材料つきの質問に出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """手で打った `ndf run --release patch` がロックを持つ間に計画の版上げが失敗しても、承認待ちを asking に載せる（#6475）。"""
    by_hand: list[dict[str, Any]] = []
    world = Releasing([answer(release="patch"), answer(), answer(release_answered=True)], [LOCK_FAILED])
    monkeypatch.setattr(world, "waiting_release", lambda _main: by_hand[0] if by_hand else None)
    plan.turn(tmp_path, world, [MAIN])
    by_hand.append({"level": "patch", "approval": APPROVAL})
    state = _turn_with_wish(tmp_path, world, "#1 を先に")
    assert state["repos"][MAIN]["release_run"]["state"] == "waiting"
    (item,) = _items(state, monkeypatch, tmp_path)
    assert (item["name"], item["result"], _material(item)) == ("patch", "asking", APPROVAL)
    assert "--approve release --head abc" in item["reason"]
    assert [kind for kind, text in world.notices if PULL in text] == ["approval"]
    # 人が「まだ出さない」と回答した後は、同じ承認待ちを載せ直さない
    assert _turn_with_wish(tmp_path, world, f"{PULL} はまだ出さない")["repos"][MAIN]["release_run"] is None
    world.answers = [answer()]
    assert _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"] is None


def test_手で打った版上げの承認待ちは_計画が起動した版上げの結果より後に書いたものだけを読む(tmp_path: Path) -> None:
    record = tmp_path / "release-approval.json"
    record.write_text(json.dumps({"pr": 19, "head": "abc", "approved": False, "level": "minor", "approval": APPROVAL}), encoding="utf-8")
    assert release_run.waiting_by_hand(tmp_path, record.name) == {"level": "minor", "approval": APPROVAL}
    out = tmp_path / release_run.OUT
    out.write_text("{}\n", encoding="utf-8")
    os.utime(out, (record.stat().st_mtime + 1,) * 2)  # 計画が起動した版上げが書いた記録は、その結果が計画へ写す
    assert release_run.waiting_by_hand(tmp_path, record.name) is None
    # 前のバージョンの NDF の記録は材料を持たない
    record.write_text(json.dumps({"pr": 19, "head": "abc", "approved": False}), encoding="utf-8")
    os.utime(record, (out.stat().st_mtime + 1,) * 2)
    assert release_run.waiting_by_hand(tmp_path, record.name) is None


SYNC_FAILED = {
    "state": "failed",
    "reason": "main を develop へ戻せない（https://github.com/o/r/pull/20。直して同じコマンドを実行し直すと続きから進む）: #20 をマージできない: 衝突",
}


def _failed(tmp_path: Path) -> Releasing:
    """patch の版上げが、戻す PR #20 をマージできずに失敗した計画。"""
    world = Releasing([answer(release="patch"), answer()], [SYNC_FAILED])
    plan.turn(tmp_path, world, [MAIN])
    assert _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"]["state"] == "failed"
    return world


def test_失敗の理由の_PR_がマージされ_残りの工程が済んでいれば_次の見回りで失敗を消す(tmp_path: Path) -> None:
    world = _failed(tmp_path)
    world.answers = [answer()]
    assert _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"]["state"] == "failed"  # まだマージされていない
    assert world.stopped_release
    world.merged, world.answers = {20}, [answer()]
    assert _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"] is None
    assert len(world.released()) == 1  # 消すだけで、版上げを起動し直さない
    assert not world.stopped_release  # 次の版上げの指示は、新しい版上げになる（#6822）


def test_失敗の理由の_PR_がマージされても_残りの工程があれば消さず_何が残るかを理由に出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _failed(tmp_path)
    world.merged, world.left, world.answers = {20}, ["v12.2.1 の GitHub Release"], [answer()]
    state = _turn_with_wish(tmp_path, world, "#1 を先に")
    run = state["repos"][MAIN]["release_run"]
    assert run["state"] == "failed" and "#20 はマージ済み" in run["reason"] and "v12.2.1 の GitHub Release" in run["reason"]
    (item,) = _items(state, monkeypatch, tmp_path)
    assert (item["result"], item["reason"]) == ("stuck", run["reason"])
    world.left, world.answers = [], [answer()]  # 理由に PR を残すので、次の見回りでも確かめ直す
    assert _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"] is None


def test_失敗した版上げを_ask_で対処済みと回答すれば消し_版上げは起動しない(tmp_path: Path) -> None:
    world = _failed(tmp_path)
    world.answers = [answer(release_resolved=True)]
    state = _turn_with_wish(tmp_path, world, "失敗した版上げは手で直したので対処済み")
    assert state["repos"][MAIN]["release_run"] is None
    assert len(world.released()) == 1
    assert not world.stopped_release


def test_版上げが終われば計画から外れ_起動できなければ失敗として知らせる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Releasing([answer(release="patch"), answer()], [{"state": "done"}])
    plan.turn(tmp_path / "a", world, [MAIN])
    state = _turn_with_wish(tmp_path / "a", world, "#1 を先に")
    assert state["repos"][MAIN]["release_run"] is None

    def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("起動できない")

    world = Releasing([answer(release="patch"), answer()], [])
    monkeypatch.setattr(world, "release", broken)
    state = plan.turn(tmp_path / "b", world, [MAIN])
    assert state["repos"][MAIN]["release_run"] == {"level": "patch", "state": "failed", "reason": "RuntimeError: 起動できない"}
    state = _turn_with_wish(tmp_path / "b", world, "#1 を先に")
    assert [kind for kind, _text in world.notices] == ["release_failed"]
    assert len([e for e in state["events"] if e["kind"] == "stuck"]) == 1


def test_人が版上げの_PR_を直接マージして新しいバージョンが出れば_待つのをやめる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    version = ["v12.2.0"]
    world = Releasing([answer(release="patch"), answer()], [WAITING])
    real = world.measure
    monkeypatch.setattr(world, "measure", lambda main, last: real(main, last)._replace(version=version[0]))
    plan.turn(tmp_path, world, [MAIN])
    assert _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"] is not None
    version[0], world.answers = "v12.2.1", [answer()]
    assert _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"] is None


@pytest.mark.parametrize("wait_for", [on_github.MERGE, on_github.REVIEW])
def test_GitHub_の上の操作を待つ版上げは_会話の承認で進めず_済んだら_approve_なしで続ける(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, wait_for: str
) -> None:
    note = on_github.wait_note(wait_for, "o/r", 19, "a" * 40)
    done: list[bool] = []
    world = Releasing(
        [answer(release="patch"), answer(release="patch", release_answered=True)],
        [{"state": "waiting", "approval": {**APPROVAL, on_github.KEY: note}}],
    )
    monkeypatch.setattr(world, "settled_on_github", lambda _main, got: got == note and bool(done), raising=False)
    plan.turn(tmp_path, world, [MAIN])
    state = _turn_with_wish(tmp_path, world, "#19 を承認する")
    run = state["repos"][MAIN]["release_run"]
    assert run["state"] == "waiting" and note["how"] in run["reason"] and "--ask" not in run["reason"]
    assert "GitHub の上" in state["judgments"][-1]["errors"][-1] and world.released() == [("release", "patch")]
    done.append(True)
    state = plan.turn(tmp_path, world)  # 判断も要望も待たない
    assert world.released() == [("release", "patch")] * 2
    assert state["repos"][MAIN]["release_run"]["state"] == "running"


def test_本番ブランチを戻す_PR_のマージを待つ版上げも_人に知らせ_まだ出さないで待つのをやめる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = on_github.wait_note(on_github.MERGE, "o/r", 19, "a" * 40)
    approval = {"what": "main を develop へ戻す PR のマージ", "pr": PULL, "head": "a" * 40, on_github.KEY: note}
    world = Releasing([answer(release="patch"), answer(), answer(release_answered=True)], [{"state": "waiting", "approval": approval}])
    monkeypatch.setattr(world, "settled_on_github", lambda _main, _note: False, raising=False)
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "#1 を先に")
    assert [kind for kind, text in world.notices if PULL in text] == ["approval"]
    assert _turn_with_wish(tmp_path, world, "#19 はまだ出さない")["repos"][MAIN]["release_run"] is None


def test_承認が必要な_trunk_でも_PATCH_は起動の前に問わず_版上げの_PR_で問う(tmp_path: Path) -> None:
    rules = judge_materials.repo_rules({"phase": "production", "branch_strategy": section("plugin")}, "main")
    assert rules["approval"]["production"] is True and rules["base"] == rules["production"]
    world = Releasing([answer(release="patch"), answer()], [WAITING], rules)
    assert plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]["release_ask"] is None
    assert world.released() == [("release", "patch")]
    assert "--approve release --head" in _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"]["reason"]


@pytest.mark.parametrize(("level", "other", "wish"), [("minor", "12.2.1", "12.3.0"), ("major", "12.3.0", "13.0.0")])
def test_バージョンを出す質問は_質問のバージョンを挙げた回答だけで通る(tmp_path: Path, level: str, other: str, wish: str) -> None:
    """承認が不要なリポジトリの MINOR・MAJOR は、起動の前に 1 回問う。"""
    yes = answer(release=level, release_answered=True)
    world = Releasing([answer(release=level), yes, yes, yes], [], OPEN)
    ask = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]["release_ask"]
    assert wish in ask["question"]
    for text in ("#1 を先に", f"{other} で出す"):  # 関係の無い要望と、AI が返した種別と違うバージョン
        state = _turn_with_wish(tmp_path, world, text)
        kept = {k: v for k, v in state["repos"][MAIN]["release_ask"].items() if k != settle_release.REFUSED}  # 断った理由は残す（#6880）
        assert kept == ask and world.released() == []
        assert wish in state["judgments"][-1]["errors"][-1] and wish in state["repos"][MAIN]["release_ask"][settle_release.REFUSED]
    state = _turn_with_wish(tmp_path, world, f"v{wish} で出す")
    assert state["repos"][MAIN]["release_ask"] is None and world.released() == [("release", level)]
    assert [kind for kind, _ in world.notices if kind == "approval"] == ["approval"]


def _production_pr() -> dict[str, Any]:
    """スプリントの PR が本番の PR を兼ねる設定（`release_pr` が偽）の決まり。"""
    rules = judge_materials.repo_rules({"phase": "initial", "branch_strategy": section("web-trunk")}, "main")
    assert rules["release"]["release_pr"] is False
    return rules


@pytest.mark.parametrize("rules", [_production_pr(), judge_materials.repo_rules({"phase": "initial"}, "main")])
@pytest.mark.parametrize("level", ["patch", "minor"])
def test_版上げの_PR_を作らない設定では_判断の_AI_がリリースを返しても起動しない(tmp_path: Path, rules: dict[str, Any], level: str) -> None:
    world = Releasing([answer(release=level)], [], rules)
    state = plan.turn(tmp_path, world, [MAIN])
    entry = state["repos"][MAIN]
    assert world.released() == [] and (entry["release"], entry["release_ask"]) == (None, None)
    assert "版上げの PR を作らない" in state["judgments"][-1]["errors"][-1]


def _ended(world: world_mod.World, main: str) -> dict[str, Any]:
    world._procs[(main, world_mod.release_world.RELEASE)].wait(30)
    assert world.releasing(main) is False
    return world.release_result(main)


def test_起動した版上げの出力から結果を読み_計画のプロセスを起動し直しても追える(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    printed: dict[str, str] = {}

    def command(*args: str) -> list[str]:
        printed["args"] = " ".join(args)
        return [sys.executable, "-c", printed["code"]]

    monkeypatch.setattr(world_mod.child_command, "ndf_command", command)
    world, main = world_mod.World(1), str(tmp_path)
    monkeypatch.setattr(world_mod.World, "_run_folder", lambda self, _main: tmp_path / "run")
    assert world.releasing(main) is False
    emit = "import json; print(json.dumps({'status': %r, 'summary': '要約', 'metrics': %r}))"
    for code, want in (
        (emit % ("ok", {"release": {"version": "1.2.4"}}), {"state": "done"}),
        (  # 負債のリファクタリングの Issue を起票した版上げは、その URL を添える（#6683）
            emit % ("ok", {"release": {"version": "1.2.4", "debt": {"issue": "https://github.com/o/r/issues/77"}}}),
            {"state": "done", "filed": ["https://github.com/o/r/issues/77"]},
        ),
        (  # 外す時機を過ぎたフィーチャートグルの Issue も添える（#6710）
            emit
            % ("ok", {"release": {"version": "1.2.4", "debt": {"issue": "", "flags": [{"issue": "https://github.com/o/r/issues/78"}]}}}),
            {"state": "done", "filed": ["https://github.com/o/r/issues/78"]},
        ),
        (emit % ("stopped", {"release": {"approval": APPROVAL}}), {"state": "waiting", "approval": APPROVAL}),
        (emit % ("stopped", {}), {"state": "failed", "reason": "要約"}),
        (
            "raise SystemExit('落ちた')",
            {"state": "failed", "reason": "ndf run --release が結果を出さずに終わった: 落ちた"},
        ),
    ):
        printed["code"] = code
        world.release(main, "patch")
        assert printed["args"] == "run --release patch"
        assert _ended(world, main) == want
    printed["code"] = "import time; time.sleep(60)"
    world.release(main, "patch", approve=True)
    assert printed["args"] == "run --release patch --approve"
    again = world_mod.World(1)  # 起動し直した計画のプロセス
    try:
        assert again.releasing(main) is True
        printed["args"] = "起動していない"
        again.release(main, "patch")  # 動いている間は 2 本目を起動しない
        assert printed["args"] == "起動していない"
    finally:
        world._procs[(main, world_mod.release_world.RELEASE)].kill()
        world._procs[(main, world_mod.release_world.RELEASE)].wait(30)
    assert again.releasing(main) is False and release_run.started_alive(tmp_path / "無い") is False


def test_承認した版上げの続きを起動するまで_次の判断はほかの版上げに置き換えない() -> None:
    entry = {**shape.new_entry(), "release": "minor", shape.RELEASE_RUN: shape.release_row("minor", shape.APPROVED)}
    before = {**entry}
    errors: list[str] = []
    settle_release.settle_release_answer(Fake([]), MAIN, entry, {"answer": answer(release="patch")}, [], errors)
    assert (entry, errors) == (before, [])


TRANSIENT_FAILED = {"state": "failed", "reason": "リリースに失敗した: Service Unavailable", "transient": True}


def test_issue_6622_一時的な失敗の版上げは間を置いて人の要望なしに流し直し_回数を使い切れば失敗として知らせる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts = int(release_run.limits.value(release_run.RETRY_LIMIT, "attempts"))
    world = Releasing([answer(release="patch"), *[answer() for _ in range(2 * attempts + 2)]], [TRANSIENT_FAILED])
    plan.turn(tmp_path, world, [MAIN])
    for count in range(1, attempts + 1):
        state = _turn_with_wish(tmp_path, world, "#1 を先に")  # 版上げが一時的な失敗で終わった
        entry = state["repos"][MAIN]
        assert (entry["release_run"], entry["release"], entry[shape.RELEASE_RETRY]["count"]) == (None, "patch", count)
        assert len(world.released()) == count  # 間隔が過ぎるまでは起動しない
        later = datetime.fromisoformat(entry[shape.RELEASE_RETRY]["at"]) + timedelta(seconds=1)
        with monkeypatch.context() as patched:
            patched.setattr(starts, "datetime", _At(later))
            plan.turn(tmp_path, world)  # 版上げを起動した周は休まずに終わる
        assert len(world.released()) == count + 1 and world.released()[-1] == ("release", "patch")
        world.results = [TRANSIENT_FAILED]
    state = _turn_with_wish(tmp_path, world, "#1 を先に")
    entry = state["repos"][MAIN]
    assert (entry["release_run"]["state"], entry["release"], entry[shape.RELEASE_RETRY]) == ("failed", None, None)
    assert [kind for kind, _text in world.notices] == ["release_failed"]  # 流し直す間は知らせず、使い切ったら 1 回だけ知らせる
    assert "transient" not in entry["release_run"]


def _At(now: datetime) -> type[datetime]:
    """`datetime.now` が `now` を返す `datetime`。"""

    class At(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> datetime:  # type: ignore[override]
            return now

    return At


def test_issue_6622_停止理由_transient_の版上げの結果だけを一時的な失敗と読む(tmp_path: Path) -> None:
    for kind, transient in (("transient", True), ("unknown", False)):
        got = {"status": "stopped", "summary": "落ちた", "metrics": {}, "cause": {"kind": kind}}
        (tmp_path / release_run.OUT).write_text(json.dumps(got) + "\n", encoding="utf-8")
        assert release_run.ended_release(tmp_path).get(release_run.TRANSIENT, False) is transient


def test_issue_7905_前のバージョンが書いた_今は無い停止理由の結果を_失敗として読む(tmp_path: Path) -> None:
    assert not causes.has("needs_human")
    got = {"status": "stopped", "summary": "人へ戻した", "metrics": {}, "cause": {"kind": "needs_human", "detail": "理由"}}
    (tmp_path / release_run.OUT).write_text(json.dumps(got) + "\n", encoding="utf-8")
    assert release_run.ended_release(tmp_path) == {"state": "failed", "reason": "人へ戻した"}


def _busy_result(capsys: pytest.CaptureFixture[str], folder: Path, exc: Exception) -> dict[str, Any]:
    """`ndf run --release` が `exc` で版上げを始めずに出す結果 JSON を、計画が読む出力へ書いて読む。"""
    from ndf.domains.run import outcome

    fields: dict[str, Any] = {"items": [], "metrics": {}, "warnings": []}
    outcome._release_stop(exc, "patch", "", fields)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / release_run.OUT).write_text(capsys.readouterr().out, encoding="utf-8")
    return release_run.ended_release(folder)


@pytest.mark.parametrize(
    "said",
    ["他のマシン b が版上げを進めている（ロックの期限 2026-12-20T00:10:00+00:00）", "このマシンの別のプロセスが版上げを進めている"],
)
def test_issue_6648_ほかのマシンか同じマシンの別のプロセスが版上げのロックを持てば_失敗でなく待ちと読む(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], said: str
) -> None:
    from ndf.domains.run import lock

    assert _busy_result(capsys, tmp_path / "busy", lock.Busy(said)) == {
        "state": shape.BUSY,
        "reason": f"版上げを始めない: {said}。ロックが外れたら判断し直す",
    }
    assert _busy_result(capsys, tmp_path / "other", lock.LockError("ロックを読めない"))["state"] == shape.FAILED  # 保存先の失敗は失敗のまま


BUSY = {"state": "busy", "reason": "版上げを始めない: 他のマシン b が版上げを進めている（ロックの期限 2026-12-20T00:10:00+00:00）"}


def _busy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Releasing:
    """patch の版上げが、ほかが版上げのロックを持つので始めずに終わった計画。"""
    world = Releasing([answer(release="patch"), *[answer() for _ in range(4)]], [BUSY])
    world.busy = True
    plan.turn(tmp_path, world, [MAIN])
    state = _turn_with_wish(tmp_path, world, "#1 を先に")
    (item,) = _items(state, monkeypatch, tmp_path)
    assert (item["result"], item["reason"]) == ("locked", BUSY["reason"])  # stuck でなく、ほかが進める版上げを待つ
    assert status.release_outlook(state, MAIN)["state"] == "held"
    assert world.notices == [] and not any(e["kind"] == "stuck" for e in state["events"])  # 失敗の知らせを出さない
    _turn_with_wish(tmp_path, world, "#1 を先に")
    assert len(world.released()) == 1  # ロックが外れるまで起動し直さない
    return world


def test_issue_6648_ほかが版上げのロックを持つ間は待ちとして出し_外れて変更が残れば人の要望なしに起動する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _busy(tmp_path, monkeypatch)
    world.busy = False
    state = plan.turn(tmp_path, world)
    assert world.released() == [("release", "patch"), ("release", "patch")]
    assert state["repos"][MAIN]["release_run"]["state"] == "running"


def _approval_notices(states: list[dict[str, Any]]) -> int:
    """リポジトリの計画が `states` の順に変わったときに、版上げの承認を人へ知らせた回数。"""
    world, state = Releasing([], []), {**shape.initial(), "repos": {}}
    for more in states:
        state["repos"] = {MAIN: {**shape.new_entry(), **more}}
        notices.notify_people(world, state, None)  # type: ignore[arg-type]
    return [kind for kind, _text in world.notices].count("approval")


def _asking(head: str) -> dict[str, Any]:
    return {"release_run": shape.release_row("patch", shape.WAITING, "出すか", approval={**APPROVAL, "head": head})}


@pytest.mark.parametrize(
    ("states", "told"),
    [
        ([_asking("abc"), {}, {}, _asking("abc")], 1),  # 計画から消えて戻った同じ承認
        ([_asking("abc"), {}, _asking("def")], 2),  # 先頭が変わった
        ([_asking("abc"), {"release_stop": {"until": None, "evidence": "まだ出さない"}}, _asking("abc")], 2),  # 却下の後に出すと決め直した
    ],
)
def test_issue_7772_版上げの承認は_計画から消えて戻っても_同じ先頭を_1_回だけ知らせる(states: list[dict[str, Any]], told: int) -> None:
    assert _approval_notices(states) == told


def test_issue_6648_先に出したバージョンに変更がすべて入っていれば_ロックが外れても起動せず_待ちを消す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = _busy(tmp_path, monkeypatch)
    world.busy, world.pending = False, False
    state = _turn_with_wish(tmp_path, world, "#1 を先に")
    assert len(world.released()) == 1
    assert (state["repos"][MAIN]["release_run"], state["repos"][MAIN]["release"]) == (None, None)
    assert _items(state, monkeypatch, tmp_path) == []


APPROVED_START = ("release", "patch", "approve")


def _approved_then(tmp_path: Path, ended: dict[str, Any], *later: dict[str, Any]) -> tuple[Releasing, dict[str, Any]]:
    """人が先頭 abc を承認した patch の版上げの続きが、`ended` で終わった周まで進めた計画。`later` はその後の判断。"""
    yes = answer(release="patch", release_answered=True)
    world = Releasing([answer(release="patch"), yes, answer(), *later, *[answer() for _ in range(3)]], [WAITING])
    world.busy = True
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "#19 を承認する")
    assert world.released() == [("release", "patch"), APPROVED_START]
    world.results = [ended]
    state = _turn_with_wish(tmp_path, world, "#1 を先に")
    assert len(world.released()) == 2  # ロックが外れるか間隔が過ぎるまでは起動しない
    return world, state


def _pass_interval(monkeypatch: pytest.MonkeyPatch, state: dict[str, Any]) -> None:
    """一時的な失敗の流し直しの間隔を過ぎた時刻にする。"""
    at = datetime.fromisoformat(state["repos"][MAIN][shape.RELEASE_RETRY]["at"])
    monkeypatch.setattr(starts, "datetime", _At(at + timedelta(seconds=1)))


def test_issue_7740_ロックを取れずに終わった承認済みの版上げは_ロックが外れたら承認を引き継いで起動する(tmp_path: Path) -> None:
    world, _state = _approved_then(tmp_path, BUSY)
    world.busy = False
    plan.turn(tmp_path, world)
    assert world.released()[2:] == [APPROVED_START]


def test_issue_7740_一時的な失敗の流し直しは_承認を引き継いで起動する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world, state = _approved_then(tmp_path, TRANSIENT_FAILED)
    _pass_interval(monkeypatch, state)
    plan.turn(tmp_path, world)
    assert world.released()[2:] == [APPROVED_START]


@pytest.mark.parametrize("ended", [BUSY, TRANSIENT_FAILED])
def test_issue_7740_待つ間に版上げの先頭が変わっていれば_承認を引き継がずに求め直す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ended: dict[str, Any]
) -> None:
    world, state = _approved_then(tmp_path, ended)
    world.busy, world.asked = False, "def"
    if ended is TRANSIENT_FAILED:
        _pass_interval(monkeypatch, state)
    plan.turn(tmp_path, world)
    assert world.released()[2:] == [("release", "patch")]
    world.results = [{"state": "waiting", "approval": {**APPROVAL, "head": "def"}}]
    state = _turn_with_wish(tmp_path, world, "#1 を先に")
    assert state["repos"][MAIN]["release_run"]["state"] == "waiting"


@pytest.mark.parametrize("ended", [BUSY, TRANSIENT_FAILED])
def test_issue_7740_待つ間にまだ出さないと回答すれば_承認を引き継がない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ended: dict[str, Any]
) -> None:
    world, state = _approved_then(tmp_path, ended, answer(release=None, release_answered=True))
    _turn_with_wish(tmp_path, world, "まだ出さない")
    world.busy = False
    if ended is TRANSIENT_FAILED:
        _pass_interval(monkeypatch, state)
        _turn_with_wish(tmp_path, world, "#1 を先に")
    else:
        plan.turn(tmp_path, world)  # 承認なしで起動し直した周は休まずに終わる
    assert APPROVED_START not in world.released()[2:]


def test_issue_7740_ロックを取れずに終わった版上げは_オーナーと理由を_失敗とせずに履歴へ残す(tmp_path: Path) -> None:
    _approved_then(tmp_path, BUSY)
    rows = history.read(tmp_path, datetime(2000, 1, 1, tzinfo=timezone.utc))
    ended = [r for r in rows if (r["kind"], r["event"]) == ("release", "end")][-1]
    assert (ended["ok"], ended["reason"]) == (True, BUSY["reason"])


def test_issue_6822_流している版上げが必須のチェックの終わるのを待つ間は_その理由を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from ndf.domains.run import check_waits

    records, real = tmp_path / "records", status.places.resolve
    monkeypatch.setattr(status.places, "resolve", lambda name, cwd, env=None: records if name == "ndf-run" else real(name, cwd, env))
    world = Releasing([answer(release="patch"), answer()], [])  # 起動した版上げは動き続ける
    state = plan.turn(tmp_path, world, [MAIN])
    (item,) = _items(state, monkeypatch, tmp_path)
    assert (item["result"], item["reason"]) == ("running", None)
    tell = check_waits.teller(records, check_waits.RELEASE)
    tell("#10 のマージを、必須のチェック e2e が待機か実行中なので断られた。終わるのを待って送り直す")
    (item,) = _items(state, monkeypatch, tmp_path)
    assert item["result"] == "running" and item["reason"].startswith("#10 のマージを、必須のチェック e2e が待機か実行中")
    tell(None)
    (item,) = _items(state, monkeypatch, tmp_path)
    assert item["reason"] is None
