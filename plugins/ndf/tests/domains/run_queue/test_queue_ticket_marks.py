"""Issue の管理先が Redmine のリポジトリの計画（#7152）: 管理先の種類を計画に残し、要望と回答の対象は `#R番号`・`redmine#番号`・`R#番号` のどれも
同じチケットと読み、人が読む文はチケットを `#R番号`、PR を `#番号` で書く。管理先が GitHub のリポジトリの文は変わらない。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.core import places, tracker
from ndf.domains.ask import store
from ndf.domains.queue import answers, open_pulls, plan, plain_wishes, settle, shape, stocktake_asks, wish_runs
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import world as world_mod
from ndf.domains.run import ai, trackers

from .test_queue_cli import _last, repo  # noqa: F401 フィクスチャ
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

HEAD = "0123456789abcdef0123456789abcdef01234567"
FORMS = ("#{}", "#R{}", "redmine#{}", "R#{}")


def _declare(main: Path, kind: str) -> None:
    (main / ".ndf").mkdir(parents=True, exist_ok=True)
    (main / ".ndf" / "project.json").write_text(json.dumps({"issues": {"primary": kind}}), encoding="utf-8")


def _entry(kind: Optional[str], **more: Any) -> dict[str, Any]:
    return {**shape.new_entry(), shape.TRACKER: kind, "authors": "all", **more}


def test_計画に管理先の種類を周ごとに設定から読んで残す(tmp_path: Path) -> None:
    main = tmp_path / "main"
    _declare(main, "redmine")
    folder = tmp_path / "queue"
    folder.mkdir()
    world = Fake([answer()])
    assert plan.turn(folder, world, [str(main)])["repos"][str(main)][shape.TRACKER] == "redmine"
    _declare(main, "github")
    world.lines = 5000  # 次の周で判断が回る
    world.answers = [answer()]
    assert plan.turn(folder, world)["repos"][str(main)][shape.TRACKER] == "github"


@pytest.mark.parametrize("form", FORMS)
def test_要望の番号は_どの書き方でも同じチケットと読み_AI_を呼ばずに反映する(form: str) -> None:
    one, two = form.format(12), form.format(3)
    assert wish_runs.run_numbers(f"{one} と {two} を流す") == [12, 3]
    assert wish_runs.urgent_numbers(f"{one} は急ぎ") == [12]
    entry = _entry("redmine", queue=[3, 4, 12])
    for text, queue in (
        (f"{one}、{two} を流す", [12, 3, 4]),
        (f"{one} を {two} より先に", [12, 3, 4]),
        (f"{two} の次に、{one} の順で流す", [3, 12, 4]),
    ):
        assert plain_wishes.reordered(entry, [{"text": text}]) == queue


def test_リポジトリを付けた番号の読み方は変わらず_宛て先のリポジトリから見た番号に書き直す() -> None:
    assert wish_runs.issue_numbers("o/redmine#12 と o/r#R13 と my-redmine#14") == [14]  # 前と同じ
    names = {"/a": "o/a", "/b": "o/b"}
    got = wish_runs.texts_by_repo("#R5 と o/b#6 を流す", "/a", names)
    assert got == {"/a": "#R5 と o/b#6 を流す", "/b": "o/a#5 と #6 を流す"}


@pytest.mark.parametrize("mark", ["#", "#R"])
@pytest.mark.parametrize("form", FORMS)
def test_判断の失敗の理由は_どちらの番号の書き方でも要望と結び付く(mark: str, form: str) -> None:
    errors = [f"{mark}12 を閉じられない: 502", f"{mark}120 を閉じられない: 502"]
    (row,) = wish_runs.outcomes(_entry("redmine"), [{"text": f"{form.format(12)} を閉じる"}], errors)
    assert (row["result"], row["reasons"]) == (wish_runs.REFLECTED, errors[:1])


@pytest.mark.parametrize(("kind", "mark"), [("redmine", "#R"), ("github", "#"), (None, "#")])
def test_要望の断りの理由は_チケットを管理先の書き方で_PR_を番号だけで書く(kind: Optional[str], mark: str) -> None:
    class Lined(Fake):
        def move_first(self, main: str, number: int) -> Optional[str]:
            return "列にいない"

    waiting = [{"issue": 3, "step": "s", "question": "q", "approval": {"head": HEAD}}]
    entry = _entry(kind, blocked=[2], approvals=waiting, **{open_pulls.PLANNED: [{"pr": 70, "why": "人の PR"}], shape.UNBLOCK: [2]})
    (row,) = wish_runs.outcomes(entry, [{"text": "#1 #2 #3 #70 を流す"}], [])
    assert [r.split(" ")[0] for r in row["reasons"]] == [f"{mark}1", f"{mark}2", f"{mark}3", "#70"]
    errors = settle.settle_answer(
        Lined([]), MAIN, entry, {"answer": answer(merge_first=[1], drop=[{"issue": 2, "why": "後"}])}, [{"text": "#R1 を先に通す"}]
    )
    assert f"{mark}1 をマージの列の先頭へ移せない: 列にいない" in errors
    assert [e.split(" ")[0] for e in errors if "blocked by 待ち" in e] == [f"{mark}2"]


@pytest.mark.parametrize(("kind", "mark"), [("redmine", "#R"), ("github", "#")])
def test_閉じた番号を流すと頼む要望の断りは_管理先の書き方で書く(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    kind: str,
    mark: str,
) -> None:
    _declare(repo, kind)
    found = SimpleNamespace(repo="o/r", issue_facts=lambda _numbers: [{"issue": 3, "closed": True}])
    monkeypatch.setattr(trackers, "open_tracker", lambda *_args, **_kw: found)
    assert queue_cli.main(["--ask", "#R3 と #9 を流す"]) != 0
    summary = _last(capsys)["summary"]
    assert f"番号を引くと、{mark}3 は閉じている・{mark}9 は Issue に無い番号" in summary


@pytest.fixture
def sent(repo: Path, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:  # noqa: F811
    """チケット 12・3 が待機し、12 が承認を待つ Redmine の計画へ、送ったメッセージ。"""
    out: list[dict[str, Any]] = []
    waiting = [{"issue": 12, "step": "approve_merge", "question": "q", "approval": {"head": HEAD}}]
    entry = _entry("redmine", queue=[12, 3, 70], approvals=waiting, **{open_pulls.PLANNED: [{"pr": 70, "why": "人の PR"}]})
    monkeypatch.setattr(queue_cli.plan, "last_cycle", lambda _f: plan.Cycle("queue-cycle-1", "PENDING", 1, {"repos": {str(repo): entry}}))
    monkeypatch.setattr(queue_cli.runner, "send_or_wait", lambda _folder, message: out.append(message) or "queue-cycle-1")
    return out


@pytest.mark.parametrize("form", ("{}", *FORMS))
def test_承認_却下_並び順の対象は_どの書き方でも同じチケットに届き_送る値は番号のまま(
    sent: list[dict[str, Any]], capsys: pytest.CaptureFixture[str], form: str
) -> None:
    target = form.format(12)
    assert queue_cli.main(["--approve", target, "--head", HEAD]) == 0
    assert _last(capsys)["summary"].startswith("#R12 の承認を")
    assert queue_cli.main(["--reject", target, "--head", HEAD, "--reason", "直す"]) == 0
    assert _last(capsys)["summary"].startswith("#R12 の却下を")
    assert queue_cli.main(["--order", f"{form.format(3)} 70 {target} {form.format(8)}"]) == 0
    got = _last(capsys)
    assert "今の並び: #R3 #70 #R12。" in got["summary"] and got["summary"].endswith("無視した: #R8")
    assert (got["metrics"]["queue"], got["metrics"]["ignored"]) == ([3, 70, 12], [8])
    assert [m.get("target", m.get("issues")) for m in sent] == [12, 12, [3, 70, 12, 8]]


def test_計画に無いリポジトリへの回答の断りも_管理先の書き方で書く(tmp_path: Path) -> None:
    _declare(tmp_path, "redmine")
    assert answers.shown_target_in(str(tmp_path), None, 12) == "#R12"
    assert answers.shown_target_in(str(tmp_path), None, answers.RELEASE) == "版上げの PR"
    assert answers.answer_refusal(_entry("redmine"), 12, HEAD) == "#R12 は承認を待っていない"


@pytest.mark.parametrize(("kind", "mark"), [("redmine", "#R"), ("github", "#")])
def test_外で済んだ承認待ちを外した文は_管理先の書き方で書く(kind: str, mark: str) -> None:
    row = {"issue": 12, "approval": {}}
    entry = _entry(kind, approvals=[row], **{shape.FACTS: [{"issue": 12, "closed": True}]})
    assert answers.drop_ended(Fake([]), MAIN, entry, row) == [  # type: ignore[arg-type]
        f"{mark}12 の承認待ちを外した（Issue {mark}12 が閉じた。人の承認ではない）"
    ]


@pytest.mark.parametrize(("kind", "mark"), [("redmine", "#R"), ("github", "#")])
def test_棚卸しの質問は管理先の書き方で書き_承認した番号を渡す(tmp_path: Path, kind: str, mark: str) -> None:
    _declare(tmp_path, kind)
    row = {"issue": 12, "action": "やらない", "reason": "目的が無くなった", "depth": "review"}
    assert stocktake_asks.keep_stocktake_question(str(tmp_path), row, "https://example.com/issues/12")
    folder = places.prepare("ndf-ask", tmp_path)
    (asked,) = store.questions(folder, True)
    assert asked["question"] == f"{mark}12 をやらないにするか" and asked["blocked"].startswith(f"{mark}12 の")
    store.settle(folder, asked["id"], store.ANSWERED, {"option": stocktake_asks.APPROVE, "note": None, "by": "オーナー"})
    assert stocktake_asks.take_approved(str(tmp_path)) == [12]


@pytest.mark.parametrize("form", FORMS)
def test_棚卸しの質問の題は_どの書き方でも同じチケットと読む(form: str) -> None:
    assert stocktake_asks._target_issue({"question": f"{form.format(12)} をやらないにするか"}) == 12


@pytest.mark.parametrize("kind", ["redmine", "github"])
def test_レフェリーへ渡す文に_番号の書き方の決まりが_Redmine_のときだけ入る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _declare(tmp_path, kind)
    seen: list[str] = []

    def call(_call: Any, prompt: str, *_args: Any) -> Any:
        seen.append(prompt)
        raise ai.Failed("指示だけを見る")

    world = world_mod.World(1)
    monkeypatch.setattr(ai, "CALLERS", dict.fromkeys(ai.CALLERS, call))
    monkeypatch.setattr(world, "_git", lambda _main: SimpleNamespace(remote_repo=lambda: "o/r"))
    with pytest.raises(ai.Failed, match="指示だけを見る"):
        world.judge(str(tmp_path), {"repo": "o/r"})
    rule, exception = tracker.writing_rule(tmp_path), "`condition` は材料の行の文のまま返す"
    assert bool(rule) == (kind == "redmine")
    if rule:
        assert seen[0].count(rule) == 1 and seen[0].endswith(rule) and exception in seen[0]
    else:
        assert "#R番号" not in seen[0] and exception not in seen[0]
