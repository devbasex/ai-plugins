"""設計書か画面モックを先に作るかの判定で分かれる、作る前の承認（#7278）: 先に作る Issue は設計の承認だけを、先に作らない Issue はモードに合わせて求める。

`ndf run` の工程と `ndf supervisor` の周を、同じ 1 つの Issue の本文でつないで流す。設計の PR の番号は 70 になる。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.ask import store
from ndf.domains.queue import decisions, design_moves, observe, plan, shape, status
from ndf.domains.queue.design_world import DesignOps
from ndf.domains.run import (
    approved_design,
    criteria_marks,
    design_ahead,
    design_first,
    flow,
    leftover,
    order,
    record,
    redesign,
    requirement_gate,
    start_conditions,
    steps,
)
from ndf.domains.run.outside import Answer, Outside

from .test_run_requirement_approval import BODY, ROW, _answer, _asked, _review, _Run
from .test_run_requirement_approval import World as _World
from .test_run_requirement_approval import _keep_labels as _keep_labels  # noqa: PLC0414 autouse の fixture

PR = "https://github.com/o/r/pull/70"
DESIGN = f"decide: 設計の承認: {PR}"
FIRST = "- 先に作る（画面モック・設計書）: 新しいページかパネルを作る"
LATER = "- 先に作らない: 今ある部品を足すだけ"
MODES = ["prototype", "standard", "strict"]


@pytest.fixture(autouse=True)
def _design_first_off() -> None:
    """conftest の同じ名前の fixture を上書きし、設計書か画面モックを先に作るかの判定を止めない。"""


def _with(row: str, body: str = BODY) -> str:
    return f"{body}\n{design_first.HEADING}\n\n{row}\n"


class World(DesignOps, _World):
    """設計の PR 70 が設計書と画面モックを持つ、`ndf supervisor` の外の口。"""

    unread = ""

    def _issues(self, main: str) -> Any:
        return self.issues

    def _design(self, url: str) -> tuple[Optional[decisions.Design], str]:
        files = ("docs/list.md", "issues/7/mock/list.html", "issues/7/mock/list--pc.png")
        return (None, self.unread) if self.unread else (decisions.Design(url, "一覧の設計", "## なぜ\n\n表が長い", "a" * 40, files), "")

    def ask_decision(self, main: str, number: int, condition: str, reason: Optional[str] = None) -> None:
        link = self.issues.link(number)
        pull = decisions.design_url(condition, link)
        facts = decisions.Facts("絞り込み", self.body, reason, *((None, "") if pull is None else self._design(pull)))
        decisions.keep_decision(main, decisions.decision_question(main, number, link, condition, facts), self.body)

    def apply_decision(self, main: str, question: dict[str, Any]) -> dict[str, Any]:
        self.keep_approved_design(main, question)
        return super().apply_decision(main, question)

    def design_merged(self, main: str, number: int, design: str) -> bool:
        return True

    @property
    def body(self) -> str:
        return self.issues.bodies[123]


class Run(_Run):
    """設計だけの回では `drawn` のファイルを、ほかの回ではコードを書く `ndf run`。"""

    note_in_issue = Outside.note_in_issue
    drawn = ("docs/list.md", "issues/7/mock/list--pc.png")
    asks: tuple[str, ...] = ()
    lacks_mock = False  # 文書の工程が、画面を変えたのに画面モックを整えないか

    def wait_on(self, number: int, unmet: Sequence[str]) -> None:
        self.github.body = start_conditions.put_section(self.github.body, start_conditions.conditions_section(unmet))

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        self.unmet = ("100 件まで出るは未実装", *self.asks) if drawing(prompt) else ()
        answer = super().ask(prompt, worktree, step, env)
        if answer.design_docs is not None and self.lacks_mock:
            answer = answer._replace(design_docs={**answer.design_docs, "screen_changed": True})
        if not drawing(prompt):
            return answer
        (worktree / "a.txt").write_text("0\n")  # 元の偽物が書くコードを、元の中身に戻す
        for name in self.drawn:
            (worktree / name).parent.mkdir(parents=True, exist_ok=True)
            (worktree / name).write_text(f"{len(self.prompts)}\n")
        met = [{"criterion": "100 件まで出る", "met": True, "test": "test_a"}]
        told = {"criteria": met, **dict.fromkeys(("behavior", "impact", "unverified", "rollback"))}
        return answer._replace(material=told)

    def design_text(self, design: str) -> Optional[str]:
        return "## 一覧の設計"

    @property
    def coded(self) -> bool:
        """設計だけの回のほかで、コードを書く AI を呼んだか。"""
        return any("次の Issue をこの作業場所で実装" in p and not drawing(p) for p in self.prompts)


def drawing(prompt: str) -> bool:
    return "## 先に作る設計（ndf run）" in prompt or "## 設計への変更要求（ndf run）" in prompt


@pytest.fixture
def main(repo: Path) -> Path:
    (repo / ".ndf/run").mkdir(exist_ok=True)
    _toggle(repo)
    return repo


def _toggle(main: Path, on: bool = True) -> None:
    features = {design_first.KEY: on}
    (main / ".ndf/settings.json").write_text(json.dumps({"version": 1, "features": features}), encoding="utf-8")


def _drive(main: Path, outside: Run, mode: str = "prototype", merged: bool = False, left: Any = None) -> dict[str, Any]:
    """Issue 7 を流す。`merged` なら、マージした PR の残りを作る続きの回にする（`claims` と同じ形）。`left` は、記録に無い残り。"""
    job = flow.Job.open(7, main / ".ndf/run", main, outside)
    if merged:
        before = {k: job.data[k] for k in ("pr", "unmet", "unmet_code", "conditions")}
        flow.reset_record(job)
        job.data = {**job.data, "before": before}
    elif left is not None:
        job.data = {**job.data, "before": left}

    def choose(job: flow.Job, step: Any) -> str:
        job.save(mode_reason="決めた理由")
        return mode

    flow.run(job, choose, steps.ACTIONS)
    return job.data


def _built(data: dict[str, Any], mode: str) -> bool:
    """実装の PR を出したか。運用中のモードでは、本番へのマージの承認（作った後の承認）で止まる。"""
    return bool(data["status"] == ("done" if mode == "prototype" else "waiting") and "pr" in data)


def _cycle(world: World, main: Path, entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    entry = entry if entry is not None else {**shape.new_entry(), "authors": "all"}
    observe.apply_decisions(world, str(main), entry)  # type: ignore[arg-type]
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    design_moves.withdraw_unneeded(world, str(main), entry)  # type: ignore[arg-type]
    design_moves.replace_designs(world, str(main), entry)  # type: ignore[arg-type]
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type]
    return entry


def _initial(main: Path) -> None:
    (main / ".ndf/project.json").write_text(json.dumps({"phase": "initial"}), encoding="utf-8")


@pytest.mark.parametrize("mode", MODES)
def test_先に作る_Issue_は_設計と_AI_のレビューの後に設計の承認を_1_件だけ求め_承認されるまで実装しない(main: Path, mode: str) -> None:
    world = World(_with(FIRST))
    outside = Run(main, world, "new_feature", _review(), _review(to_decide=[]))
    data = _drive(main, outside, mode)
    assert data["status"] == "done", data["reason"]
    assert (outside.calls.count("ask"), outside.calls.count("review"), outside.coded) == (1, 1, False)
    assert outside.calls.index("ask") < outside.calls.index("review") and "close" not in outside.calls
    entry = _cycle(world, main)
    entry = _cycle(world, main, entry)  # 設計の承認は、要求の承認へ置き換えない
    (asked,) = _asked(main)
    assert asked["decide"]["condition"] == DESIGN and entry["queue"] == [] and outside.kinds_asked == []
    assert "- [ ] 100 件まで出る" in world.body  # 設計だけの回は、受け入れ条件を満たしたと数えない
    assert _drive(main, outside, mode, merged=True)["status"] == "stopped" and not outside.coded  # 計画の外で流しても作らない

    _answer(main, decisions.APPROVE)
    assert _cycle(world, main, entry)["queue"] == [123]
    data = _drive(main, outside, mode)
    assert _built(data, mode), data["reason"]
    assert outside.coded and len(_asked(main)) == 1 and not criteria_marks.has_requirement(world.body)


def _unset(main: Path) -> None:
    """トグルもフェーズも設定に書いていないリポジトリにする。"""
    (main / ".ndf/settings.json").unlink()
    assert "phase" not in json.loads((main / ".ndf/project.json").read_text(encoding="utf-8"))


def test_設定に何も書いていなければ_先に作ると判定して本文に残し_設計の承認を得るまで実装しない(main: Path) -> None:
    _unset(main)
    world = World(BODY)
    outside = Run(main, world, "new_feature", _review(), _review(to_decide=[]))
    outside.design_answer = {"screen_mock": True, "design_document": True, "row": "新しいページ", "reason": "一覧を足す"}
    data = _drive(main, outside, "standard")
    assert data["status"] == "done", data["reason"]
    assert f"{design_first.HEADING}\n\n- 先に作る（画面モック・設計書）: 新しいページ" in world.body
    entry = _cycle(world, main)
    (asked,) = _asked(main)
    assert asked["decide"]["condition"] == DESIGN and entry["queue"] == [] and not outside.coded
    _answer(main, decisions.APPROVE)
    assert _cycle(world, main, entry)["queue"] == [123]
    data = _drive(main, outside, "standard", merged=True)
    assert _built(data, "standard") and outside.coded, data["reason"]


@pytest.mark.parametrize("tidy", [True, False])
def test_設定に何も書いていなければ_先に作らない_Issue_は要求の承認の後に作り_設計書の章と画面モックが整うまで_PR_を出さない(
    main: Path, tidy: bool
) -> None:
    _unset(main)
    world = World(BODY)
    outside = Run(main, world, "new_feature", _review(), _review(to_decide=[]))
    outside.lacks_mock = not tidy
    _drive(main, outside, "standard")
    assert f"{design_first.HEADING}\n\n- 先に作らない: 小さな直し" in world.body
    entry = _cycle(world, main)
    (asked,) = _asked(main)
    assert asked["decide"]["condition"] == ROW and not outside.coded
    _answer(main, decisions.APPROVE)
    assert _cycle(world, main, entry)["queue"] == [123]
    data = _drive(main, outside, "standard")
    assert outside.coded and _built(data, "standard") is tidy
    assert tidy or (data["status"], "pr" in outside.calls) == ("stopped", False)


def test_設計の承認の資料に_設計書とモック_受け入れ条件_決めることが載り_承認した設計を本文に残す(main: Path) -> None:
    world = World(_with(FIRST))
    outside = Run(main, world, "new_feature", _review(), _review(to_decide=[]))
    outside.asks = ("decide: 列の幅を固定するか → 推す案: 固定しない（理由: 語が切れる）",)
    _drive(main, outside)
    entry = _cycle(world, main)
    (asked,) = _asked(main)  # 設計を書く AI が見つけた決めることも、別の質問にしない
    assert asked["findings"] == [
        "表が長い",
        "何のために作るか: 一覧から目当ての行をすぐ見つけられる",
        "受け入れ条件: 名前を入れて絞り込むと、名前に語を含む行だけが出る",
        "受け入れ条件: 100 件まで出る",
        "変えないこと: 一覧の並び順",
        "決めること: 絞り込みの履歴を残すか残さないか → 推す案: 残さない（理由: 後から消せない）",
        "決めること: 列の幅を固定するか → 推す案: 固定しない（理由: 語が切れる）",
    ]
    assert [link["title"] for link in asked["links"] if link["kind"] == "doc"] == [
        "docs/list.md",
        "issues/7/mock/list.html",
        "issues/7/mock/list--pc.png",
    ]
    _answer(main, decisions.APPROVE)
    world.unread = "GitHub が落ちている"
    entry = _cycle(world, main, entry)
    assert entry["queue"] == [] and approved_design.approved_of(world.body) is None  # 記録を残せるまで進めない
    world.unread = ""
    assert _cycle(world, main, entry)["queue"] == [123]
    kept = approved_design.approved_of(world.body)
    assert kept is not None and (kept.pull, kept.commit, len(kept.files)) == (PR, "a" * 40, 3)


def test_設計の承認で決まったとおりに_受け入れ条件を直してから実装する(main: Path) -> None:
    world = World(_with(FIRST))
    edit = {"row": 2, "text": "50 件まで出る", "why": "遅い", "changes_meaning": True}
    outside = Run(main, world, "other", _review(edit, to_decide=[]), _review(edit, to_decide=[]))
    _drive(main, outside)
    assert "- [ ] 100 件まで出る" in world.body
    entry = _cycle(world, main)
    _answer(main, decisions.APPROVE)
    _cycle(world, main, entry)
    data = _drive(main, outside, merged=True)
    assert data["status"] == "done", data["reason"]
    assert "- [ ] 50 件まで出る" in world.body and "50 件まで出る" in outside.prompts[-1]


def test_変更要求の後は_設計だけを直して_新しい_PR_の承認を求める(main: Path) -> None:
    world = World(_with(FIRST))
    outside = Run(main, world, "other", *(_review(to_decide=[]) for _ in range(2)))
    _drive(main, outside)
    entry = _cycle(world, main)
    _answer(main, decisions.CHANGE, "列を減らす")
    entry = _cycle(world, main, entry)
    assert entry["queue"] == [123]
    outside.next_pr = 71
    data = _drive(main, outside, merged=True)
    assert data["status"] == "done", data["reason"]
    entry["queue"] = []
    entry = _cycle(world, main, entry)
    (waiting,) = [q for q in _asked(main) if q["state"] == store.WAITING]
    assert waiting["decide"]["condition"] == DESIGN.replace("/70", "/71") and entry["queue"] == [] and not outside.coded


def test_設計だけの回でコードを変えたら_承認の前にマージしない(main: Path) -> None:
    outside = Run(main, World(_with(FIRST)), "other", _review())
    outside.drawn = ("docs/list.md", "src/list.py")
    data = _drive(main, outside)
    assert data["status"] == "stopped" and "pr" not in data
    assert "src/list.py" in outside.prompts[-1] and "- docs/list.md" not in outside.prompts[-1]  # 直す AI に、取り消すファイルを渡す


@pytest.mark.parametrize(("path", "stray"), [("docs/a.html", False), ("README.md", False), ("a/b.PNG", False), ("web/a.html", True)])
def test_設計の_PR_に入れてよいのは_文書と画像と_文書のディレクトリの下だけ(path: str, stray: bool) -> None:
    assert design_ahead.outside_design([path]) == ([path] if stray else [])


@pytest.mark.parametrize(
    ("files", "only"),
    [
        (("issues/7/design.md", "issues/7/first-read-samples.md"), True),
        (("issues/7-8/design-detail.md", "issues/7-8/mock/list.html", "issues/7-8/mock/list.PNG"), True),
        (("issues/7/design.md", "src/list.py"), False),
        (("issues/7/design.md", "issues/7/list.py"), False),
        (("issues/7/design.md", "skills/list/SKILL.md"), False),
        (("issues/7/notes.md",), False),  # 設計書もモックも無い
        (("docs/manual.md",), False),
        ((), False),
        (None, False),  # 読めない
    ],
)
def test_設計だけの_PR_とみなすのは_Issue_のディレクトリの設計書と画面モックだけの変更(files: tuple[str, ...] | None, only: bool) -> None:
    assert design_ahead.only_design(files) is only


@pytest.mark.parametrize(
    ("files", "only"),
    [
        (("docs/list/design.md", "docs/list/mock/list.html", "docs/list/mock/list.png"), True),
        (("design/list.md",), True),
        (("docs/list/design.md", "src/list.py"), False),
        (("docs/list/design.md", "docs/conf.py"), False),  # 文書のディレクトリの下のコード
        (("docs/list/design.md", "docs/glossary/terms/一覧.json", "docs/list/columns.csv"), True),  # 用語集などのデータ（#8110）
        (("docs/list/design.md", "docs/package.json"), False),
        (("docs/list/design.md", "docs/site/tsconfig.build.json"), False),
        (("docs/list/design.md", "docs/site/app.config.json"), False),
        (("docs/list/design.md", "docs/.site/theme.json"), False),
        (("docs/list/design.md", "config/list.json"), False),
        (("docs/list/design.md", "web/list.html"), False),  # モックでなく、画面のコード
        ((), False),
        (None, False),
    ],
)
def test_設計だけの回が作った_PR_は_設計書の保存先によらず_文書と画面モックだけなら設計だけとみなす(
    files: tuple[str, ...] | None, only: bool
) -> None:
    assert design_ahead.only_design(files, drawn=True) is only


def test_設計だけの回が作った_PR_は_後の実装の回の後も記録から分かる(main: Path) -> None:
    world = World(_with(FIRST))
    outside = Run(main, world, "other", _review(), _review(to_decide=[]))
    assert _drive(main, outside)["pr"] == 70
    _apply(world, decisions.APPROVE, APPROVED_AT)
    outside.next_pr = 71
    data = _drive(main, outside, merged=True)
    assert data["pr"] == 71 and outside.coded and not data[design_ahead.DRAWING], data["reason"]
    turns = record.issue_turns(main / ".ndf/run")
    assert design_ahead.drawn_pulls(turns[7]) == {70}


def test_同じ_PR_を後の回が実装に使えば_設計だけの回の_PR_と数えない() -> None:
    turns = [{"pr": 70, design_ahead.DRAWING: True}, {"pr": None}, {"pr": 70, design_ahead.DRAWING: False}, {"pr": 71}]
    assert design_ahead.drawn_pulls(turns) == set()


def test_prototype_で先に作らない_Issue_は_作る前の承認を求めずに実装する(main: Path) -> None:
    world = World(_with(LATER))
    outside = Run(main, world, "new_feature", _review())
    data = _drive(main, outside)
    _cycle(world, main)
    assert data["status"] == "done", data["reason"]
    assert (outside.coded, outside.kinds_asked, _asked(main)) == (True, [], [])


@pytest.mark.parametrize("mode", ["standard", "strict"])
def test_standard_の類で先に作らない_Issue_は_要求の承認を求める(main: Path, mode: str) -> None:
    world = World(_with(LATER))
    outside = Run(main, world, "new_feature", _review(to_decide=[]))
    assert _drive(main, outside, mode)["status"] == "stopped" and not outside.coded
    entry = _cycle(world, main)
    (asked,) = _asked(main)
    assert asked["decide"]["condition"] == ROW
    _answer(main, decisions.APPROVE)
    _cycle(world, main, entry)
    assert _built(_drive(main, outside, mode), mode) and outside.coded


def test_設計の承認を待つ間は流している_Issue_に数えず_status_に設計の承認を待っていると出る(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = World(_with(FIRST))
    _drive(main, Run(main, world, "other", _review()))
    entry = _cycle(world, main)
    assert (entry["running"], entry["queue"], [w["issue"] for w in entry[shape.WAITS]]) == ([], [], [123])
    state = {**shape.initial(), "repos": {str(main): entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    (item,) = [i for i in status.state_result("queue", main, None)["items"] if i["kind"] == "issue"]
    assert item["name"] == "#123" and DESIGN in item["reason"] and item["asks"] == [q["id"] for q in _asked(main)]


@pytest.mark.parametrize("row", [None, LATER, FIRST])
def test_要求の承認を待つ_prototype_の_Issue_は_質問を取り下げて流し_判定に従って進む(main: Path, row: Optional[str]) -> None:
    _initial(main)
    _toggle(main, on=False)
    world = World(BODY if row is None else _with(row))
    outside = Run(main, world, "new_feature", _review(), _review())
    _drive(main, outside)
    entry = _cycle(world, main)
    assert [q["state"] for q in _asked(main)] == [store.WAITING]  # トグルを On にする前に出した質問

    _toggle(main)
    entry = _cycle(world, main, entry)
    assert [q["state"] for q in _asked(main)] == [store.RETRACTED]
    assert _cycle(world, main, entry)["queue"] == [123]
    data = _drive(main, outside)
    assert data["status"] == "done", data["reason"]
    assert (len(outside.design_asked), outside.coded) == (int(row is None), row != FIRST)
    assert [q["state"] for q in _asked(main)] == [store.RETRACTED]


# マージ済みの設計の PR 70 の残り
LEFT = {"pr": 70, "unmet": [DESIGN, "作りの残りが未実装"], "unmet_code": True, "conditions": None}


def _moved(main: Path, row: Optional[str]) -> tuple[World, Run, dict[str, Any]]:
    """設計の承認の質問を出した後に、要求の承認に置き換えた Issue。"""
    _toggle(main)
    waiting = f"{BODY}\n## 着手の条件\n\n- {DESIGN}\n"
    world = World(waiting if row is None else _with(row, waiting))
    entry = _cycle(world, main)
    _toggle(main, on=False)
    entry = _cycle(world, main, entry)
    assert f"- [ ] {ROW}（材料の設計: {PR}）" in world.body and [q["state"] for q in _asked(main)] == [store.RETRACTED]
    outside = Run(main, world, "other", _review(), _review())
    return world, outside, entry


@pytest.mark.parametrize(("row", "initial"), [(None, True), (FIRST, True), (FIRST, False)])
def test_要求の承認に置き換えた設計は_承認の前にトグルを_On_にすると_設計の承認へ戻して待つ(
    main: Path, row: Optional[str], initial: bool
) -> None:
    if initial:
        _initial(main)
    world, outside, entry = _moved(main, row)
    assert _drive(main, outside, left=LEFT)["status"] == "stopped"  # 要求の承認の材料をまとめて待つ
    entry["queue"] = []
    entry = _cycle(world, main, entry)

    _toggle(main)
    for _ in range(3):
        entry = _cycle(world, main, entry)
    (question,) = [q for q in _asked(main) if q["state"] == store.WAITING]
    assert question["decide"]["condition"] == DESIGN and entry["queue"] == [] and not criteria_marks.has_requirement(world.body)
    assert any(point.startswith("決めること: ") for point in question["findings"])  # 要求の承認の材料にあったもの
    assert _drive(main, outside)["status"] == "stopped" and not outside.coded  # 計画の外で流しても作らない

    _answer(main, decisions.APPROVE)
    assert _cycle(world, main, entry)["queue"] == [123]
    data = _drive(main, outside)
    assert data["status"] == "done" and outside.coded, data["reason"]


CHANGED = f"- [x] {DESIGN}（変更要求: オーナー・2026-12-27）"


def _redrawn(world: World, main: Path, outside: Run, entry: dict[str, Any]) -> None:
    """変更要求の付いた設計 70 を、人へ問わずに直し、直した設計 71 の承認だけを問うと確かめる。"""
    outside.next_pr = 71
    data = _drive(main, outside, left=LEFT)
    assert data["status"] == "done" and data[design_ahead.DRAWING] and not outside.coded, data["reason"]
    assert "## 設計への変更要求（ndf run）" in outside.prompts[0] and not criteria_marks.has_requirement(world.body)
    entry["queue"] = []
    _cycle(world, main, entry)
    assert [q["decide"]["condition"] for q in _asked(main) if q["state"] == store.WAITING] == [DESIGN.replace("/70", "/71")]


def test_判定の無い_Issue_のマージ済みの設計に変更要求があれば_要求の承認に置き換えずに設計だけを直す(main: Path) -> None:
    world = World(f"{BODY}\n## 着手の条件\n\n{CHANGED}\n")
    entry = _cycle(world, main)
    assert entry["queue"] == [123] and _asked(main) == []
    _redrawn(world, main, Run(main, world, "other", _review(to_decide=[])), entry)


def test_変更要求の付いた設計を要求の承認に置き換えて取り下げると_変更要求の回答を付けたまま戻し_直す前の設計の承認を問わない(
    main: Path,
) -> None:
    _initial(main)
    _toggle(main, on=False)
    world = World(f"{BODY}\n## 着手の条件\n\n{CHANGED}\n")
    outside = Run(main, world, "other", _review(to_decide=[]), _review(to_decide=[]))
    assert _drive(main, outside, left=LEFT)["status"] == "stopped"  # 要求の承認に置き換え、材料をまとめて待つ
    assert criteria_marks.redesign_of(world.body) is None and criteria_marks.requirement_pending(world.body)

    _toggle(main)
    entry = _cycle(world, main)
    assert CHANGED in world.body.splitlines() and criteria_marks.redesign_of(world.body) == PR
    entry = _cycle(world, main, entry)
    assert entry["queue"] == [123] and _asked(main) == []
    _redrawn(world, main, outside, entry)


@pytest.mark.parametrize(("row", "asks"), [(None, ROW), (FIRST, DESIGN)])
def test_要求の承認に置き換えた設計は_承認の前に_ndf_run_だけで流しても_実装しない(main: Path, row: Optional[str], asks: str) -> None:
    _initial(main)
    world, outside, _ = _moved(main, row)
    _toggle(main)
    assert _drive(main, outside, left=LEFT)["status"] == "stopped" and not outside.coded
    assert [c["text"] for c in start_conditions.read_conditions(world.body) if not c["checked"] and c["kind"] == "decide"] == [asks]


@pytest.mark.parametrize(
    ("rows", "stage"),
    [
        (f"- [x] {DESIGN}（承認する: オーナー・2026-12-26）", design_ahead.Stage.BUILD),
        (f"- [x] {DESIGN}（要求の承認に置き換えた）", design_ahead.Stage.DRAW),
        (f"- [x] {DESIGN}（{requirement_gate.WITHDRAWN}）", design_ahead.Stage.DRAW),
        (f"- [x] {DESIGN}（先に作るかの判定で、この承認は必要でなくなった）", design_ahead.Stage.DRAW),  # 言い方を変える前の文（#7739）
        (f"- [x] {DESIGN}（要求の承認に置き換えた）\n- [x] {ROW}（承認する: オーナー・2026-12-26）", design_ahead.Stage.BUILD),
        (f"- [x] {DESIGN}（要求の承認に置き換えた）\n- {ROW}", design_ahead.Stage.DRAW),
    ],
)
@pytest.mark.parametrize("continuing", [True, False])
def test_置き換えたか取り下げた設計の承認は_続きの回でも承認と数えない(rows: str, stage: design_ahead.Stage, continuing: bool) -> None:
    assert design_ahead.design_stage(f"{BODY}\n## 着手の条件\n\n{rows}\n", [], continuing) is stage


def test_運用中のリポジトリの要求の承認と_人が受け入れ条件で求めた承認は_取り下げない(main: Path) -> None:
    waiting = f"\n## 着手の条件\n\n- {ROW}\n"
    world = World(f"{BODY}{waiting}")
    _cycle(world, main)
    assert [q["state"] for q in _asked(main)] == [store.WAITING] and world.body == f"{BODY}{waiting}"
    _initial(main)
    world.issues.bodies[123] = named = f"{BODY}- [ ] {ROW}\n{waiting}"
    _cycle(world, main)
    assert [q["state"] for q in _asked(main)] == [store.WAITING] and world.body == named


def test_設計の承認を待つ間に先に作らないと書き換えると_prototype_は承認を取り下げて実装する(main: Path) -> None:
    _initial(main)
    world = World(_with(FIRST))
    outside = Run(main, world, "other", _review())
    _drive(main, outside)
    entry = _cycle(world, main)
    world.issues.bodies[123] = world.body.replace(FIRST, LATER)
    entry = _cycle(world, main, entry)
    assert [q["state"] for q in _asked(main)] == [store.RETRACTED]
    assert _cycle(world, main, entry)["queue"] == [123]
    data = _drive(main, outside, merged=True)
    assert data["status"] == "done" and outside.coded, data["reason"]


@pytest.mark.parametrize(("before", "after", "coded"), [(LATER, FIRST, False), (FIRST, LATER, True)])
def test_見直しの後_作業場所を作る前に判定を書き換えると_書き換えた判定の承認に従う(
    main: Path, monkeypatch: pytest.MonkeyPatch, before: str, after: str, coded: bool
) -> None:
    world = World(_with(before))
    outside = Run(main, world, "other", _review(), _review())
    reread, swaps = steps.design_judge.reread, [after]

    def rewriting(job: flow.Job) -> None:
        if swaps:
            world.issues.bodies[123] = world.body.replace(before, swaps.pop())
        reread(job)

    monkeypatch.setattr(steps.design_judge, "reread", rewriting)
    data = _drive(main, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.coded is coded and (start_conditions.section_text(world.body, design_ahead.HEADING) is not None)
    _cycle(world, main)
    assert [q["decide"]["condition"] for q in _asked(main)] == ([] if coded else [DESIGN])
    assert all("前の実装をやり直す" not in p for p in outside.prompts)


def test_トグルが_Off_なら_本文に判定があっても_要求の承認を求め_設計の承認を要求の承認へ置き換える(main: Path) -> None:
    _toggle(main, on=False)
    _initial(main)
    world = World(_with(FIRST))
    outside = Run(main, world, "new_feature", _review())
    assert _drive(main, outside)["status"] == "stopped" and not outside.coded
    _cycle(world, main)
    (asked,) = _asked(main)
    assert asked["decide"]["condition"] == ROW
    moved = World(_with(FIRST, f"{BODY}\n## 着手の条件\n\n- {DESIGN}\n"))
    _cycle(moved, main)
    assert f"- [ ] {ROW}（材料の設計: {PR}）" in moved.body


APPROVED_AT, CHANGED_AT, AGAIN_AT = (f"オーナー・2026-12-29T{at}:00.5+00:00" for at in ("17:57", "18:13", "19:30"))


def _answered(row: str, said: str) -> str:
    """着手の条件の設計の承認の行の回答が `row` で、`## 進行` に回答 `said`（`<選択肢>: <回答者>・<時刻>`）がある本文。"""
    option, _, stamp = said.partition(": ")
    return f"{BODY}\n## 着手の条件\n\n- [x] {DESIGN}（{row}）\n\n## 進行\n\n- {option}: {DESIGN}（{stamp}）\n"


def _apply(world: World, option: str, stamp: str) -> None:
    by, _, at = stamp.partition("・")
    question = {"answer": {"option": option, "note": None, "by": by, "at": at}, "decide": {"issue": 123, "condition": DESIGN}}
    decisions.apply_answer(question, world.issues)  # type: ignore[arg-type]


def _design_rows(world: World) -> list[str]:
    section = start_conditions.conditions_text(world.body)
    return [line for line in (section or "").splitlines() if DESIGN in line]


def test_承認の後に変更要求が届くと_着手の条件の行が変更要求に替わって設計を直す回になり_改めて承認すると実装の回になる() -> None:
    world = World(f"{BODY}\n## 着手の条件\n\n- {DESIGN}\n")
    _apply(world, decisions.APPROVE, APPROVED_AT)
    assert design_ahead.design_stage(world.body, [], True) is design_ahead.Stage.BUILD
    _apply(world, decisions.CHANGE, CHANGED_AT)
    _apply(world, decisions.APPROVE, APPROVED_AT)  # 前の回答を写し直しても戻らない
    assert _design_rows(world) == [f"- [x] {DESIGN}（変更要求: {CHANGED_AT}）"]
    assert design_ahead.design_stage(world.body, [], True) is design_ahead.Stage.DRAW
    _apply(world, decisions.APPROVE, AGAIN_AT)
    assert _design_rows(world) == [f"- [x] {DESIGN}（承認する: {AGAIN_AT}）"]
    assert design_ahead.design_stage(world.body, [], True) is design_ahead.Stage.BUILD


def test_設計の承認の行が書き直されて無くなった後の変更要求も_着手の条件に残り_設計を直す回になる() -> None:
    world = World(f"{BODY}\n## 着手の条件\n\n- check: sandbox-repo: 動く\n")
    _apply(world, decisions.CHANGE, CHANGED_AT)
    assert _design_rows(world) == [f"- [x] {DESIGN}（変更要求: {CHANGED_AT}）"]
    assert design_ahead.design_stage(world.body, [], True) is design_ahead.Stage.DRAW


@pytest.mark.parametrize(
    ("row", "said", "stage"),
    [
        (f"承認する: {APPROVED_AT}", f"変更要求: {CHANGED_AT}", design_ahead.Stage.DRAW),
        (f"変更要求: {CHANGED_AT}", f"承認する: {APPROVED_AT}", design_ahead.Stage.DRAW),
        (f"変更要求: {CHANGED_AT}", f"承認する: {AGAIN_AT}", design_ahead.Stage.BUILD),
        (f"承認する: {AGAIN_AT}", f"変更要求: {CHANGED_AT}", design_ahead.Stage.BUILD),
        (f"承認する: {CHANGED_AT}", f"変更要求: {CHANGED_AT}", design_ahead.Stage.DRAW),
        ("承認する: オーナー・2026-12-29", f"変更要求: {CHANGED_AT}", design_ahead.Stage.DRAW),
        (f"承認する: {AGAIN_AT}", "変更要求: オーナー・2026-12-29", design_ahead.Stage.DRAW),
        ("確かめた", f"変更要求: {CHANGED_AT}", design_ahead.Stage.DRAW),
    ],
    ids=[
        "進行の変更要求が新しい",
        "行の変更要求が新しい",
        "進行の承認が新しい",
        "行の承認が新しい",
        "同じ時刻",
        "承認が日付だけ",
        "変更要求が日付だけ",
        "承認の時刻が無い",
    ],
)
def test_着手の条件と進行の回答が食い違えば新しい方を採り_決まらなければ実装を始めない(
    row: str, said: str, stage: design_ahead.Stage
) -> None:
    assert design_ahead.design_stage(_answered(row, said), [], True) is stage


def test_直した設計の承認を待つ間は_変更要求より前の承認を承認と数えない() -> None:
    old = f"## 進行\n\n- 承認する: {DESIGN}（{APPROVED_AT}）\n- 変更要求: {DESIGN}（{CHANGED_AT}）\n"
    redrawn = DESIGN.replace("/70", "/71")
    assert leftover.design_waits([redrawn], f"{BODY}\n## 着手の条件\n\n- {redrawn}\n\n{old}")
    assert not leftover.design_waits([redrawn], f"{BODY}\n## 着手の条件\n\n- [x] {redrawn}（承認する: {AGAIN_AT}）\n\n{old}")


REDRAWN = DESIGN.replace("/70", "/71")
CHANGE_ROW = f"- [x] {DESIGN}（変更要求: {CHANGED_AT}）"


@pytest.mark.parametrize("flipped", [False, True], ids=["新しい行が上", "新しい行が下"])
@pytest.mark.parametrize(
    ("redrawn", "design", "stage"),
    [
        (f"- {REDRAWN}", None, design_ahead.Stage.WAIT),
        (f"- [ ] {REDRAWN}", None, design_ahead.Stage.WAIT),
        (f"- [x] {REDRAWN}（承認する: {AGAIN_AT}）", None, design_ahead.Stage.BUILD),
        (f"- [x] {REDRAWN}（変更要求: {AGAIN_AT}）", PR.replace("/70", "/71"), design_ahead.Stage.DRAW),
    ],
    ids=["回答待ち", "回答待ち（空のチェックボックスあり）", "承認", "もう一度変更要求"],
)
def test_7615_直した設計の承認の行と前の変更要求の行は_並びによらず同じに読む(
    redrawn: str, design: Optional[str], stage: design_ahead.Stage, flipped: bool
) -> None:
    rows = [CHANGE_ROW, redrawn] if flipped else [redrawn, CHANGE_ROW]
    body = f"{BODY}\n## 着手の条件\n\n{chr(10).join(rows)}\n"
    assert criteria_marks.redesign_of(body) == design
    assert design_ahead.design_stage(body, [], True) is stage


def test_7615_変更要求の行だけが残る本文は_設計を直す回に入る() -> None:
    body = f"{BODY}\n## 着手の条件\n\n{CHANGE_ROW}\n"
    assert criteria_marks.redesign_of(body) == PR and design_ahead.design_stage(body, [], True) is design_ahead.Stage.DRAW


def test_7615_直した設計の承認の行が変更要求の行より上でも_承認の質問を_1_件だけ出し_承認まで流さない(main: Path) -> None:
    world = World(_with(FIRST, f"{BODY}\n## 着手の条件\n\n- {REDRAWN}\n{CHANGE_ROW}\n"))
    entry = _cycle(world, main)
    entry = _cycle(world, main, entry)
    assert [(q["decide"]["condition"], q["state"]) for q in _asked(main)] == [(REDRAWN, store.WAITING)] and entry["queue"] == []


class Interrupted(Run):
    """実装の AI が動いている間か、マージの順番を待つ間に、承認した設計へ変更要求が届く `ndf run`。"""

    next_change: Any = None

    def interrupt(self) -> None:
        if self.next_change is not None:
            self.next_change()
            self.next_change = None

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        self.interrupt()
        return answer

    def pull_merged(self, pr: int) -> bool:
        return pr in self.finished


def _building(main: Path, row: Optional[str]) -> tuple[World, Interrupted]:
    """承認した設計 70 の後の、これから実装する Issue。次に出す PR は 71。"""
    record = f"{approved_design.HEADING}\n\n- 設計の PR: {PR}\n- 承認したコミット: `{'a' * 40}`\n- ファイル: `docs/list.md`\n"
    body = BODY if row is None else _with(row)
    world = World(f"{body}\n## 着手の条件\n\n- [x] {DESIGN}（承認する: {APPROVED_AT}）\n\n{record}")
    outside = Interrupted(main, world, "other", *(_review(to_decide=[]) for _ in range(3)))
    outside.next_pr = 71
    return world, outside


def _redesigned(world: World, outside: Run, data: dict[str, Any]) -> None:
    """コードをマージせずに設計だけを直し、直した設計 71 の承認を待つ行を残したと確かめる。"""
    assert data["status"] == "done" and data[design_ahead.DRAWING] and outside.calls.count("merge") == 1, data["reason"]
    assert "## 設計への変更要求（ndf run）" in outside.prompts[-1]
    assert DESIGN.replace("/70", "/71") in [c["text"] for c in start_conditions.read_conditions(world.body) if not c["checked"]]


@pytest.mark.parametrize(("mode", "row"), [("prototype", FIRST), ("prototype", None), ("standard", FIRST), ("light", FIRST)])
def test_実装の途中で変更要求が届くと_次の工程の境目で止まり_設計を直す回へ戻る(main: Path, mode: str, row: Optional[str]) -> None:
    world, outside = _building(main, row)
    outside.next_change = lambda: _apply(world, decisions.CHANGE, CHANGED_AT)
    data = _drive(main, outside, mode, left=LEFT)
    _redesigned(world, outside, data)
    ran = [t["step"] for t in data["times"]]
    first = ran.index("write_tests" if mode == "standard" else "build")
    assert ran[first + 2] == "review_criteria"  # 次の工程は、始めずに戻る


@pytest.mark.parametrize("mode", ["prototype", "light"])
def test_マージの順番を待つ間に変更要求が届いても_実装をマージせずに設計を直す回へ戻る(
    main: Path, mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, outside = _building(main, FIRST)
    wait = order.wait_turn

    def interrupted(*args: Any, **kwargs: Any) -> order.Turn:
        if not criteria_marks.redesign_of(world.body) and outside.calls.count("pr") == 1:
            _apply(world, decisions.CHANGE, CHANGED_AT)
        return wait(*args, **kwargs)

    monkeypatch.setattr(order, "wait_turn", interrupted)
    data = _drive(main, outside, mode, left=LEFT)
    if mode == "light":  # マージの承認の後に届いても戻る
        flow.answer(flow.Job.open(7, main / ".ndf/run", main, outside), True)
        data = _drive(main, outside, mode, left=LEFT)
    _redesigned(world, outside, data)


def test_PR_がマージされた後に変更要求が届いても_設計を直す回へは戻さない(main: Path) -> None:
    world, outside = _building(main, FIRST)
    outside.finished = {71}
    _apply(world, decisions.CHANGE, CHANGED_AT)
    job = flow.Job.open(7, main / ".ndf/run", main, outside)
    job.data = {**job.data, "mode": "prototype", "pr": 71}
    assert not redesign.back_to_design(job)
