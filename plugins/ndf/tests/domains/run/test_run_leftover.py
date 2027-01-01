"""マージ済みの PR の残りが確かめだけの Issue は、どのマシンも流さない（#6059）。

2 台のマシンは、同じ bare のリポジトリの clone と、マシンごとの記録で表す。マージした PR は 2 台で共有する。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import git as git_adapter
from ndf.adapters.github import Pull
from ndf.domains.queue import run_progress
from ndf.domains.run import advance, flow, leftover, lock, owners, report
from ndf.domains.run.outside import Answer, Outside

from .conftest import git
from .test_run import Fake, _with_phase

BODY = "表を出す\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n- [ ] 実機で見える\n"
LEFT = "human: 実機で見える 【開く所】 一覧の画面 【すること】 開き直す 【よい状態】 表が出る 【行える場所】 スマートフォン"
# 条件の形で書いてあるが、AI がコードを書けば満たせると回答する残り（check: と human: だけの残りはコードの作業にしない。#6687）
CODE_LEFT = "after: #9 の後に一覧へ出す"


class Shared(Fake):
    """マージした PR を 2 台で共有する GitHub。`code` は残りにコードの作業があるか。"""

    code = False

    def __init__(self, main: Path, merged: list[Pull], body: str = BODY):
        super().__init__(main)
        self.merged, self.unmet = merged, (LEFT,)
        self.issue_text = {"title": "直す", "body": body}

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        got = super().ask(prompt, worktree, step, env)
        (worktree / "a.txt").write_text(f"{len(self.merged)} {prompt}\n")
        return got._replace(unmet_code=self.code)

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        super().merge(pr, head, checks, seconds, interval, method)
        pull = Pull(70 + len(self.merged), "closed", True, head, "run/7", "main", self.bodies[-1], "", "u", "MEMBER")
        self.merged.insert(0, pull)

    def merged_pull(self, branch: str) -> Optional[Pull]:
        return next((p for p in self.merged if p.head_ref == branch), None)


@pytest.fixture
def machines(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """マシンの名前と偽の GitHub を渡すと、そのマシンの clone で Issue 7 を流して記録を返す。
    前と違うマシンは、前のマシンの計画が止まって受け持ちの期限（#7877）を過ぎた後に流す。"""
    ran: list[str] = []
    _with_phase(repo, "initial")
    git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(repo.parent / "b"))
    places = {"a": repo, "b": repo.parent / "b"}
    monkeypatch.setattr(advance.git.Git, "remote_repo", lambda self: "o/r")

    def go(who: str, outside: Fake) -> dict[str, Any]:
        monkeypatch.setenv(lock.MACHINE_ENV, who)
        ran.append(who)
        turns = sum(before != after for before, after in zip(ran, ran[1:]))
        late = timedelta(seconds=owners.limits.value(owners.LIMIT, "seconds") * turns)
        monkeypatch.setattr(owners, "_now", lambda: datetime.now(timezone.utc) + late)
        monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
        return advance.run_all([7], 1, places[who])[0].data

    go.places = places  # type: ignore[attr-defined]
    return go


def _rows(main: Path) -> list[dict[str, Any]]:
    return report.progress_rows(main / ".ndf/run", [7])


def test_確かめ待ちになった_Issue_を_別のマシンも同じマシンも流さず_2_本目の_PR_を作らない(machines: Any) -> None:
    merged: list[Pull] = []
    assert machines("a", Shared(machines.places["a"], merged))["status"] == flow.DONE
    for who in ("b", "a", "b"):
        outside = Shared(machines.places[who], merged)
        data = machines(who, outside)
        assert (outside.calls, data["status"], data["pr"], data["unmet"]) == ([], flow.DONE, 70, [LEFT])
    assert len(merged) == 1
    rows = _rows(machines.places["b"])  # 流さなかったマシンの queue も、記録から確かめ待ちとして読む
    assert run_progress.read_states(rows, [7], lambda n: False)[7] == (flow.PARTIAL, None, LEFT)
    assert lock.read_locks(git_adapter.Git(machines.places["b"]), "origin") == {}


@pytest.mark.parametrize("who", ["a", "b"])
def test_残りがコードの作業なら_どのマシンでも_マージ済みの_PR_と残りを_AI_に渡して続きを流す(machines: Any, who: str) -> None:
    merged: list[Pull] = []
    first = Shared(machines.places["a"], merged)
    first.code, first.unmet = True, (CODE_LEFT, LEFT)
    machines("a", first)
    outside = Shared(machines.places[who], merged)
    outside.unmet = ()
    data = machines(who, outside)
    assert (data["status"], data["unmet"], len(merged)) == (flow.DONE, [], 2)
    assert outside.calls.count("pr") == 1 and "close" in outside.calls
    assert "PR #70 がマージ済みで" in outside.prompts[0] and f"- {LEFT}" in outside.prompts[0]


@pytest.mark.parametrize("who", ["a", "b"])
def test_受け入れ条件が書き換えられてコードの作業が増えたら_流し直せる(machines: Any, who: str) -> None:
    merged: list[Pull] = []
    machines("a", Shared(machines.places["a"], merged))
    outside = Shared(machines.places[who], merged, f"{BODY}- [ ] CSV にも出す\n")
    machines(who, outside)
    assert "ask" in outside.calls and len(merged) == 2


def test_done_の記録がある開き直した_Issue_は_新しい実行として最初の工程から新しいブランチで流す(
    machines: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Outside, "reopened_since", lambda self, number, since: True)
    merged: list[Pull] = []
    first = Shared(machines.places["a"], merged)
    first.unmet = ()
    before = machines("a", first)
    outside = Shared(machines.places["a"], merged, "別の失敗を直す")
    outside.unmet = ()
    data = machines("a", outside)
    assert (before["status"], data["status"], len(merged)) == (flow.DONE, flow.DONE, 2)
    assert [t["step"] for t in data["times"]][:4] == ["mode", "review_criteria", "split", "prepare"]
    assert outside.calls == ["ask", "check", "pr", "merge", "close"] and "別の失敗を直す" in outside.prompts[0]
    assert data["usd"] == before["usd"] * 2  # 費用は前の実行から引き継ぐ


@pytest.mark.parametrize("readable", [True, False])
def test_done_の記録がある_Issue_が閉じているか読めなければ_流さない(
    machines: Any, monkeypatch: pytest.MonkeyPatch, readable: bool
) -> None:
    merged: list[Pull] = []
    first = Shared(machines.places["a"], merged)
    first.unmet = ()
    machines("a", first)

    def closed(self: Outside, number: int) -> bool:
        if not readable:
            raise RuntimeError("届かない")
        return True

    monkeypatch.setattr(Shared, "issue_closed", closed, raising=False)
    outside = Shared(machines.places["a"], merged)
    assert (machines("a", outside)["status"], outside.calls, len(merged)) == (flow.DONE, [], 1)


def test_マージ済みの_PR_を読めなければ_流さずに止まる(machines: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(self: Outside, branch: str) -> None:
        raise RuntimeError("届かない")

    monkeypatch.setattr(Shared, "merged_pull", broken)
    outside = Shared(machines.places["b"], [])
    data = machines("b", outside)
    assert (data["status"], data["reason"], outside.calls) == (flow.STOPPED, "マージ済みの PR を確かめられないので進めない: 届かない", [])


def test_マーカーは_チェックとほかの章の追記では外れず_条件か進行の書き換えで外れる() -> None:
    left = leftover.read_note(
        "要約\n\n" + leftover.pull_note({"unmet": ["human: a\nb", "human: c"], "conditions": leftover.conditions_hash(BODY)})
    )
    assert left is not None and (left["unmet"], left["unmet_code"]) == (["human: a b", "human: c"], False)
    same = [BODY, BODY.replace("[ ]", "[x]"), f"{BODY}\n## ndf supervisor の追記\n\n補足\n"]
    assert [leftover.waits(left, body) for body in same] == [True] * 3
    changed = [BODY.replace("一覧", "帳票"), f"{BODY}\n## 進行\n\n実機で落ちた\n"]
    assert [leftover.waits(left, body) for body in changed] == [False] * 2


def test_マーカーの無い前のバージョンの_PR_は_一覧だけを読み_進行が書かれるまで待つ() -> None:
    old = leftover.read_note("要約\r\n\r\n満たしていない受け入れ条件（Issue は開いたまま残す）:\r\n- human: 実機\r\n\r\nRefs #7\r\n")
    assert old == {"unmet": ["human: 実機"], "unmet_code": False, "conditions": None}
    assert leftover.waits(old, BODY) and not leftover.waits(old, f"{BODY}\n## 進行\n\n確かめた\n")
    assert leftover.read_note("要約\n\nCloses #7\n") is None


def test_最後にマージした_PR_は_開いた_PR_とフォークの同名ブランチを除いて選ぶ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def pull(number: int, merged: bool, fork: bool) -> Pull:
        return Pull(number, "closed", merged, "h", "run/7", "main", "", "", "u", "NONE", cross_repository=fork)

    class Reader:
        def pulls_by_head(self, branches: list[str]) -> dict[str, list[Pull]]:
            return {branches[0]: [pull(4, False, False), pull(3, True, True), pull(2, True, False), pull(1, True, False)]}

    monkeypatch.undo()
    monkeypatch.setattr(Outside, "_hub", lambda self: Reader())
    found = Outside(tmp_path, "o/r", "").merged_pull("run/7")
    assert found is not None and found.number == 2


@pytest.mark.parametrize("who", ["a", "b"])
def test_未実装の行と人の確かめが混ざった残りは_AI_がコードの作業なしと回答しても確かめ待ちにせず続きを流す(
    machines: Any, who: str
) -> None:
    merged: list[Pull] = []
    first = Shared(machines.places["a"], merged)
    first.unmet = ("選ぶ口と流す制御が未実装", LEFT)  # AI は unmet_code を偽で返した（#6312 の起点の #6304）
    assert machines("a", first)["status"] == flow.DONE
    assert first.waited == []  # 未実装の行があるので条件待ちにしない
    assert "code=yes" in merged[0].body
    outside = Shared(machines.places[who], merged)
    outside.unmet = (LEFT,)
    data = machines(who, outside)
    assert (data["status"], data["unmet"], len(merged)) == (flow.DONE, [LEFT], 2)
    assert "PR #70 がマージ済みで" in outside.prompts[0] and "- 選ぶ口と流す制御が未実装" in outside.prompts[0]


@pytest.mark.parametrize(
    ("unmet", "code", "left"),
    [
        (["human: 実機で見える", "after: #5", "count: `is:issue label:x` >= 3"], False, False),
        (["human: 実機で見える", "未実装"], False, True),
        (["after: 番号の無い行"], False, True),
        (["human: 実機で見える"], True, False),
        (["check: ai-plugins の ndf supervisor（実機）: 続きを流さない", "human: 実機で見える"], True, False),
        (["check: ai-plugins の ndf supervisor（実機）: 続きを流さない", "未実装"], False, True),
        ([], True, True),
    ],
)
def test_残りのコードの作業は_条件の形で書かれていない行があれば有り_check_と_human_の行だけなら無い(
    unmet: list[str], code: bool, left: bool
) -> None:
    assert leftover.code_left({"unmet": unmet, leftover.CODE: code}) is left


@pytest.mark.parametrize(("code", "written"), [(False, [(7, [LEFT])]), (True, [])])
def test_残りが確かめだけの_partial_は残りを本文の着手の条件に書き_コードの作業が残れば書かない(
    machines: Any, code: bool, written: list[tuple[int, list[str]]]
) -> None:
    outside = Shared(machines.places["a"], [])
    outside.code = code
    if code:
        outside.unmet = (CODE_LEFT, LEFT)
    machines("a", outside)
    assert outside.waited == written  # コードの作業が残れば ndf supervisor が続きを流すので、条件待ちにしない（#6154）


def test_着手の条件が揃った後の確かめだけの_Issue_は_マージ済みの_PR_と残りを_AI_に渡して流す(machines: Any) -> None:
    merged: list[Pull] = []
    machines("a", Shared(machines.places["a"], merged))
    outside = Shared(machines.places["b"], merged)
    outside.settled, outside.unmet = True, ()  # ndf supervisor が条件待ちのラベルを外した（#6154）
    data = machines("b", outside)
    assert (data["status"], data["unmet"], len(merged)) == (flow.DONE, [], 2)
    assert "close" in outside.calls and "PR #70 がマージ済みで" in outside.prompts[0]


@pytest.fixture
def unreviewed(monkeypatch: pytest.MonkeyPatch) -> None:
    """受け入れ条件の見直しの工程の無いモードで流す。設計の承認を待つかはその工程が先に見るので、マージの前の確かめまで進むのは、この工程が無いときである。"""

    def light(job: flow.Job, step: Any) -> str:
        job.save(mode_reason="決めた理由")
        return "light"

    monkeypatch.setattr(advance.steps, "choose_mode", light)


# 設計の PR だけがマージされた Issue の残り（devbasex/nd-factory#1440・#6551）。AI は設計の PR の欄を置き換え記号のまま返した
DESIGN_LEFT = "decide: 設計の承認: <この設計の PR の URL>"
DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/70"
APPROVED = f"{BODY}\n## 着手の条件\n\n- [x] {DESIGN}（承認する: オーナー・2026-12-19T17:30:00+00:00）\n"


def _design_merged(machines: Any, merged: list[Pull]) -> Shared:
    """設計の PR をマージして、設計の承認とコードの作業を残した 1 回目。"""
    first = Shared(machines.places["a"], merged)
    first.code, first.unmet = True, (DESIGN_LEFT, "作りの残りが未実装")
    assert machines("a", first)["status"] == flow.DONE
    return first


def test_残りが設計の承認とコードの作業の両方なら_設計の承認の行だけを_PR_の_URL_で着手の条件に書き_承認まで流さない(
    machines: Any,
) -> None:
    merged: list[Pull] = []
    first = _design_merged(machines, merged)
    assert first.waited == [(7, [DESIGN])]  # 作りの残りは書かず、置き換え記号は今の PR の URL で埋める
    for who in ("b", "a"):  # 条件待ちのラベルが付いたまま、判断がキューに入れて流しても
        outside = Shared(machines.places[who], merged)
        data = machines(who, outside)
        assert (outside.calls, data["status"], len(merged)) == ([], flow.DONE, 1)


@pytest.mark.parametrize("who", ["a", "b"])
def test_設計が承認されると_残りの作りを_マージ済みの_PR_と残りを_AI_に渡して流しマージまで進む(machines: Any, who: str) -> None:
    merged: list[Pull] = []
    _design_merged(machines, merged)
    outside = Shared(machines.places[who], merged, APPROVED)
    outside.settled, outside.unmet = True, ()  # ndf supervisor が承認を写し、条件待ちのラベルを外した
    data = machines(who, outside)
    assert (data["status"], data["unmet"], len(merged)) == (flow.DONE, [], 2)
    assert "close" in outside.calls and "- 作りの残りが未実装" in outside.prompts[0]


CHANGED = f"""{BODY}
## 着手の条件

- [x] {DESIGN}（変更要求: オーナー・2026-12-25T10:00:00+00:00）
- [ ] {LEFT}

## 直す所

- 表の 3 行目の語を直す（オーナー・2026-12-25T10:00:00+00:00）
"""


class Redesign(Shared):
    """2 本目の PR で設計を直す GitHub。AI は残りに `answered` だけを書くが、PR は Issue を閉じない（`unmet` があるときの形）。"""

    answered: tuple[str, ...] = ()

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        return super().ask(prompt, worktree, step, env)._replace(unmet=list(self.answered))


@pytest.mark.usefixtures("unreviewed")
@pytest.mark.parametrize("who", ["a", "b"])
@pytest.mark.parametrize(
    ("code", "unmet", "waited"),
    [
        (False, (), []),  # AI が承認の行を書かなくても問う
        (False, (DESIGN, LEFT), [LEFT]),  # AI が前の設計の PR の行を写しても、直した PR の承認にする
        (True, ("作りの残りが未実装",), []),  # 作りの残りは承認の後に流す
    ],
)
def test_設計に変更要求があると_直す所を_AI_へ渡して新しい_PR_で直し_その_PR_の承認を問う(
    machines: Any, who: str, code: bool, unmet: tuple[str, ...], waited: list[str]
) -> None:
    merged: list[Pull] = []
    _design_merged(machines, merged)
    outside = Redesign(machines.places[who], merged, CHANGED)
    outside.next_pr, outside.settled, outside.code, outside.answered = 71, True, code, unmet  # ndf supervisor が条件待ちのラベルを外した
    data = machines(who, outside)
    assert (data["status"], len(merged)) == (flow.DONE, 2) and "close" not in outside.calls
    assert "- 表の 3 行目の語を直す" in outside.prompts[0] and "## 設計への変更要求（ndf run）" in outside.prompts[0]
    assert outside.waited == [(7, [DESIGN.replace("/70", "/71"), *waited])]


@pytest.mark.usefixtures("unreviewed")
def test_承認の前にラベルが外れて流れても_設計の承認が決まるまでマージに進まず止まる(machines: Any) -> None:
    merged: list[Pull] = []
    _design_merged(machines, merged)
    outside = Shared(machines.places["b"], merged)
    outside.settled, outside.unmet = True, ()  # 人がラベルを手で外した
    data = machines("b", outside)
    assert (data["status"], data["step"], len(merged)) == (flow.STOPPED, "merge", 1)
    assert "設計の承認" in data["reason"] and "merge" not in outside.calls


# 受け入れ条件の設計の承認の行に、オーガナイザーがチェックを付けた本文（#6554・devbasex/nd-factory#1440）
CRITERIA_CHECKED = f"{BODY}- [x] decide: 設計の承認（オーナー）: https://github.com/o/r/pull/70\n"


def test_受け入れ条件の設計の承認の行にチェックが付けば_前の残りに設計の承認があってもマージに進む(machines: Any) -> None:
    merged: list[Pull] = []
    _design_merged(machines, merged)
    outside = Shared(machines.places["b"], merged, CRITERIA_CHECKED)
    outside.settled, outside.unmet = True, ()
    data = machines("b", outside)
    assert (data["status"], len(merged)) == (flow.DONE, 2) and "merge" in outside.calls


@pytest.mark.usefixtures("unreviewed")
def test_設計の承認が決まらないときの停止理由に_待っている設計の_PR_と書く行の形が出る(machines: Any) -> None:
    merged: list[Pull] = []
    _design_merged(machines, merged)
    waiting = f"{BODY}\n## 着手の条件\n\n- [ ] {DESIGN}\n"
    outside = Shared(machines.places["b"], merged, waiting)
    outside.settled, outside.unmet = True, ()
    data = machines("b", outside)
    assert data["status"] == flow.STOPPED
    assert "https://github.com/o/r/pull/70" in data["reason"]
    assert f"`## 着手の条件` に `- [x] {DESIGN}`" in data["reason"]


@pytest.mark.parametrize("row", [DESIGN, DESIGN_LEFT])
def test_承認の済んだ続きの回に_AI_が設計の承認を残りに書いても_着手の条件を書き直さない(machines: Any, row: str) -> None:
    merged: list[Pull] = []
    _design_merged(machines, merged)
    outside = Shared(machines.places["b"], merged, APPROVED)
    outside.settled, outside.code, outside.unmet, outside.next_pr = True, True, (row, "まだ残る作り"), 71
    machines("b", outside)
    assert outside.waited == []


@pytest.mark.parametrize(
    ("unmet", "body", "waits"),
    [
        ([DESIGN, "未実装"], BODY, True),
        ([DESIGN, "未実装"], APPROVED, False),
        ([DESIGN.replace("/70", "/71"), "未実装"], APPROVED, True),  # 後から出した設計は、前の設計の承認では決まらない（#7871）
        ([DESIGN.replace("/70", "/69"), "未実装"], APPROVED, False),  # 後の設計を承認すれば、前の設計の承認を待たない
        ([DESIGN, "未実装"], f"{BODY}\n## 進行\n\n- 承認する: {DESIGN}（オーナー・2026-12-19）\n", False),
        (["未実装"], f"{BODY}- [ ] decide: 設計の承認（オーナー）: 仕分けの表\n", True),  # 受け入れ条件に残る承認も見る
        (["未実装"], BODY, False),  # 設計の承認を持たない partial は今までどおり流し直す
        ([DESIGN, "未実装"], CRITERIA_CHECKED, False),  # 受け入れ条件の同じ行のチェックは決まった記録（#6554）
        ([DESIGN, "未実装"], BODY.replace("- [ ] 一覧に出る", "- [x] 一覧に出る"), True),  # ほかの行のチェックでは決まらない
        ([DESIGN, "未実装"], f"{BODY}- [x] decide: 方針の選択: 表か一覧か\n", True),  # ほかの判断のチェックでも決まらない
    ],
)
def test_設計の承認が決まっていない残りは_コードの作業があっても流さずに待つ(unmet: list[str], body: str, waits: bool) -> None:
    left = {"unmet": unmet, leftover.CODE: True, leftover.CONDITIONS: leftover.conditions_hash(body)}
    assert leftover.waits(left, body) is waits


def test_承認の後に行うという追記があっても_設計の承認が残れば着手の条件に書いて待たせ_終わったと知らせない(machines: Any) -> None:
    """計画が人の要望を写した追記（devbasex/nd-factory#1498・#6597）は承認の記録でない。"""
    merged: list[Pull] = []
    body = f"{BODY}\n## ndf supervisor の追記\n\n- ステージ 3 は設計のオーナーの承認（decide: 設計の承認）の後に、子の Issue に分けて行う\n"
    first = Shared(machines.places["a"], merged, body)
    first.code, first.unmet = True, (DESIGN_LEFT, "作りの残りが未実装")
    machines("a", first)
    assert first.waited == [(7, [DESIGN])] and "close" not in first.calls


# 設計の PR のマージの後の残り（devbasex/nd-factory#1589・#6670）。設計の承認は `設計の承認:` で始まらず、自身を待つ `after:` が続く
INCIDENT_LEFT = (
    "decide: 設計の承認（オーナー）。モックを見せたうえで、9 項目を承認する",
    "after: o/r#7 の設計の承認の後に、子の Issue を起票する",
)


@pytest.mark.parametrize("own", [INCIDENT_LEFT[1], "after: #7"])
def test_設計の承認_で始まらない残りも_PR_の_URL_の行で着手の条件に書き_自身を待つ_after_は書かずに残りの作業にする(
    machines: Any, own: str
) -> None:
    first = Shared(machines.places["a"], [])
    first.unmet = (INCIDENT_LEFT[0], own)  # AI はコードの作業が無いと回答した
    data = machines("a", first)
    assert data["status"] == flow.DONE and data[leftover.CODE] is True
    assert first.waited == [(7, [DESIGN])]


REJECTED, REDESIGNED = (f"decide: 設計の承認: https://github.com/o/r/pull/{n}" for n in (69, 70))


@pytest.mark.parametrize(("own_row", "started"), [(REDESIGNED, False), (REJECTED, True)], ids=["直した設計", "直す前の設計"])
def test_変更要求に沿って直した設計がマージ済みなら_承認の行を足して流さず_同じ設計を直し直さない(
    machines: Any, own_row: str, started: bool
) -> None:
    """PR 70 が設計を直してマージされ、本文にはまだ直す前の設計 69 への回答しか無い（#7639）。"""
    note = leftover.pull_note({"unmet": ["一覧を作る", own_row], "unmet_code": True, "conditions": "0" * 16})
    pull = Pull(70, "closed", True, "a" * 40, "run/7", "main", note, "", "u", "MEMBER")
    human = "human: 実機で見る"
    body = f"{BODY}\n## 着手の条件\n\n- [x] {REJECTED}（変更要求: オーナー・2026-12-29T23:49:58+00:00）\n- {human}\n"
    outside = Shared(machines.places["b"], [pull], body)
    outside.settled = True  # 条件待ちのラベルが外れた後
    data = machines("b", outside)
    assert bool(data.get("times")) is started  # 工程を始めたか
    if not started:
        assert outside.waited == [(7, [REDESIGNED, human])] and data["status"] == flow.DONE
        assert lock.read_locks(git_adapter.Git(machines.places["b"]), "origin") == {}
