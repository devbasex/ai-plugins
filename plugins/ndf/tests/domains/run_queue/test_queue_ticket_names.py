"""課題発見・棚卸し・確かめ・起票・担当者付けの、人が読む文の番号（#7153）: 管理先が Redmine ならチケットを `#R番号`、PR を `#番号` で書き、
JSON の番号と名前は変えない。管理先が GitHub の文は変わらない。確かめの Issue の行は、どの書き方でも同じチケットと読む。"""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.core import tracker
from ndf.domains.backlog import actions
from ndf.domains.queue import (
    discover,
    discover_run,
    doc_split,
    doc_split_world,
    history,
    setting_patrol,
    shape,
    stocktake,
    stocktake_operations,
    stocktake_pulls,
    stocktake_run,
    take_ready,
    verify_cycle,
    verify_plan,
    verify_results,
    verify_run,
)
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import world as world_mod
from ndf.domains.run import spend

from . import test_queue_discover_run as finding
from .test_queue_discover import Discovering, set_ranks
from .test_queue_plan import Fake, _close  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_ticket_marks import FORMS, _declare, _entry
from .test_queue_verify import CONTEXT, RESTART, Issues, _body
from .test_queue_verify_cycle import Outside, _dbos_closed  # noqa: F401 フィクスチャ

KINDS = pytest.mark.parametrize(("kind", "mark"), [("redmine", "#R"), ("github", "#")])


@pytest.fixture
def main(tmp_path: Path) -> Path:
    place = tmp_path / "main"
    place.mkdir()
    return place


def _shown(mark: str) -> Callable[[int], str]:
    return tracker.ticket_ref if mark == "#R" else tracker.issue_ref


class Marked(Issues):
    """管理先の書き方で番号を書く、偽の管理先。"""

    mark = "#"

    def ref(self, number: int) -> str:
        return f"{self.mark}{number}"


@KINDS
def test_課題発見の結果と落とした理由と本文は_管理先の書き方で書き_起票した番号の値は変えない(tmp_path: Path, kind: str, mark: str) -> None:
    outside: Any = finding.Outside({"bug": [finding.cand("new"), finding.cand("opened"), finding.cand("again")]})
    outside.ref = _shown(mark)
    keys = {title: discover_run.key_of({**finding.cand(title), "aspect": "bug"}) for title in ("opened", "again")}
    outside.rows = [finding._row(7, keys["opened"]), finding._row(8, keys["again"], "closed", "not_planned")]
    outside.verdicts = [finding.holds(0), finding.holds(1, verdict=discover_run.RECONSIDER, issue=8)]
    got = discover_run.discover(tmp_path, outside, ["bug"], None, "human", finding.budget())
    body = got["metrics"]["discover"]
    assert body["filed"] == [101, 102] and f"起票 2（{mark}101・{mark}102）" in got["summary"]
    assert [row["reason"] for row in body["dropped"]] == [f"{discover_run.DUPLICATE}（{mark}7）"]
    assert f"「やらない」で閉じた {mark}8 の再検討条件" in outside.filed[1][1]


@KINDS
def test_課題発見が起票した出来事と_順位を付ける棚卸しの理由は_管理先の書き方で書く(kind: str, mark: str) -> None:
    set_ranks(1)
    entry = _entry(kind, **{shape.DISCOVER_RUN: {"state": shape.RUNNING, "at": "2026-12-26T00:00:00+00:00"}})
    happened = discover.observe_discover(Discovering(), {**shape.initial(), "repos": {"/r": entry}}, "/r", entry)
    assert happened[0].startswith(f"課題発見が {mark}41 を起票した")
    assert f"計画が起票した {mark}41 に" in entry[shape.STOCKTAKE_RUN]["why"]
    assert entry[shape.DISCOVER_RANKS] == [41]


@KINDS
def test_棚卸しの結果は_チケットを管理先の書き方で_PR_を番号だけで書く(
    main: Path, monkeypatch: pytest.MonkeyPatch, kind: str, mark: str
) -> None:
    _declare(main, kind)
    monkeypatch.setattr(stocktake_run, "read_inputs", lambda _main: {"since": "v1", "approved": []})
    row = {"pr": 70, "action": "link", "reason": "同じ所を直す", "issue": 8, "assigned": True, "error": None}
    after = stocktake_run.After(
        lambda _skip, _admitted: take_ready.Assigned([4]),
        lambda: stocktake_pulls.Settled([row]),
        lambda _numbers: stocktake_operations.Labeled([5]),
    )
    answer = {"fixed": 0, "closed": 0, "pending": [], "summary": "済んだ", "blocked": None}
    held = SimpleNamespace(keep=lambda *_args: None)
    got = stocktake_run.stocktake(
        main, lambda *_args: (dict(answer), spend.Spend()), lambda _name: [], lambda _main: nullcontext(held), after
    )
    ended = {**got["metrics"][stocktake_run.KEY], "error": None}
    for said in (got["summary"], stocktake.result_text(ended, partial(shape.issue_name, _entry(kind)))):
        assert f"本人に付けた 1 件（{mark}4）" in said and f"（{mark}5）" in said
        assert f"#70 関わる Issue に結び付ける {mark}8（" in said and "本人に付けた PR: #70" in said
    assert (ended["assigned"], ended["labeled"], ended["triaged"]) == ([4], [5], [row])
    last = _entry(kind, **{shape.STOCKTAKE_LAST: {**ended, "at": "2026-12-26T00:00:00+00:00"}})
    (item,) = stocktake.status_items(str(main), last)
    assert f"（{mark}4）" in item["reason"] and item["assigned"] == [4]


@KINDS
def test_人が決めた_PR_の扱いの結果も_結び付けた_Issue_を管理先の書き方で書く(
    main: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], kind: str, mark: str
) -> None:
    _declare(main, kind)
    row = {"pr": 70, "action": "link", "reason": "同じ", "issue": 8, "assigned": False, "error": None}
    monkeypatch.setattr(queue_cli.cli_input, "read_json", lambda _path: {"decisions": []})
    monkeypatch.setattr(queue_cli, "_pull_desk", lambda *_args: None)
    monkeypatch.setattr(stocktake_pulls, "settle", lambda *_args: stocktake_pulls.Settled([row]))
    queue_cli._settle_pulls(main, main, "x.json", False)
    got = json.loads(capsys.readouterr().out)
    assert f"#70 関わる Issue に結び付ける {mark}8（同じ）" in got["summary"] and got["metrics"]["pulls"] == [row]


@KINDS
def test_担当者とラベルを付けた結果と失敗の理由は_管理先の書き方で書く(
    main: Path, monkeypatch: pytest.MonkeyPatch, kind: str, mark: str
) -> None:
    issues: Any = SimpleNamespace(ref=_shown(mark), my_id=lambda: 1, open_rows=lambda: [])
    failed = [{"number": 6, "error": "権限が無い"}]
    monkeypatch.setattr(actions, "each_number", lambda *_args: ([4], failed))
    monkeypatch.setattr(take_ready, "_ready_numbers", lambda *_args: [4, 6])
    monkeypatch.setattr(take_ready.stocktake_wanted, "waiting_among", lambda *_args: set())
    got = take_ready.take_result("queue", issues, main, {}, ())
    assert got["summary"].endswith(f"本人に付けた {mark}4") and got["metrics"]["assigned"] == [4]
    assert got["warnings"] == [f"本人に付けられなかった Issue: {mark}6（権限が無い）"]
    assert f"{mark}6（権限が無い）" in str(stocktake_operations.label_operations(issues, [6], None).note)


@KINDS
def test_文書の切り替えの起票と前の_Issue_の文は_管理先の書き方で書く(main: Path, kind: str, mark: str) -> None:
    _declare(main, kind)
    target = doc_split_world.SplitTarget("docs/a.md", 5, 4, "断片へ分ける")
    opened: list[int] = []
    look = SimpleNamespace(off=False, targets=(target,), passed=(), releases=False, base="main", keep=None)
    world: Any = SimpleNamespace(
        split_look=lambda _main: look,
        titled_open=lambda *_args: opened[0] if opened else None,
        open_pull_count=lambda _main: 0,
        umbrella=lambda *_args: 900,
    )
    entry = _entry(kind)
    (said,) = doc_split.observe_split(world, str(main), entry)
    assert f"Issue {mark}900 を作った" in said and f"Issue {mark}900 を作った" in entry[doc_split.DOC_SPLIT]["said"]
    issues = entry[doc_split.DOC_SPLIT]["issues"]
    assert issues == {"docs/a.md": 900}
    assert doc_split._file_if_needed(world, str(main), issues)[0].endswith(f"docs/a.md（{mark}900）")
    opened.append(900)
    assert doc_split._file_if_needed(world, str(main), issues)[0] == f"切り替えの Issue {mark}900 が開いている"


@KINDS
def test_設定の_Issue_を作った知らせは_管理先の書き方で書く(main: Path, kind: str, mark: str) -> None:
    _declare(main, kind)
    draft = {"title": "NDF の設定を決める", "body": "本文", "keys": ["queue.parallel"], "items": []}
    found = {"at": "2026-01-01T00:00:00+00:00", "setup": "yes", "setup_reason": None, "rows": [], "sent": {}, "asks": [], "left": []}
    world: Any = SimpleNamespace(
        settings_running=lambda _main: False,
        settings_result=lambda _main: {"error": None, **found, "notices": None, "troubles": [], "issue": draft},
        settings_issues=lambda _main: [],
        umbrella=lambda *_args: 900,
        sub_patrol=lambda *_args: None,
    )
    entry = {**_entry(kind), setting_patrol.KEY: {"run": {"at": found["at"]}}}
    (said,) = setting_patrol.observe_settings(world, {"repos": {str(main): entry}}, str(main), entry)
    assert f"Issue {mark}900 を作った" in said and f"Issue {mark}900 を作った" in entry[setting_patrol.KEY]["said"]


@pytest.mark.parametrize("form", FORMS)
def test_確かめの_Issue_の行は_どの書き方でも同じチケットと読み_書く行の形は変えない(form: str) -> None:
    text = verify_plan.verify_issue_text("trial-session", [{"issue": 12, "text": RESTART, "alone": True}, {"issue": 3, "text": "見る"}])
    assert f"- #12{verify_plan.MARKS[verify_plan.ALONE]}: {RESTART}" in text
    written = text.replace("- #12", f"- {form.format(12)}").replace("- #3:", f"- {form.format(3)}:")
    assert verify_plan.verify_issue_rows(written) == verify_plan.verify_issue_rows(text)
    assert [r["issue"] for r in verify_plan.verify_issue_rows(written)[1]] == [12, 3]


@pytest.mark.parametrize("form", ("{}", *FORMS))
def test_ndf_verify_の引数は_どの書き方でも同じチケットと読む(form: str) -> None:
    assert verify_run._parser().parse_args([form.format(12)]).issue == 12


@pytest.mark.usefixtures("_dbos_closed")
@KINDS
def test_ndf_verify_の結果と本文に残す文は_管理先の書き方で書き_metrics_の番号は変えない(tmp_path: Path, kind: str, mark: str) -> None:
    rows = [{"issue": 101, "text": RESTART}]
    issues = Marked({101: _body(RESTART), 201: verify_plan.verify_issue_text("trial-session", rows)})
    issues.mark = mark
    got = verify_run.run_verify(tmp_path, 201, Outside(issues, [{"kind": "ai", "do": "見る", "rows": [RESTART]}]))
    assert got["summary"] == f"確かめの Issue {mark}201: 通った 1 行"
    assert (got["metrics"]["verify"]["issue"], got["metrics"]["verify"]["results"][0]["issue"]) == (201, 101)
    assert f"通った: {mark}101 {RESTART}" in issues.bodies[201] and f"・確かめの Issue {mark}201）" in issues.bodies[101]


@KINDS
def test_移った先へ写した結果は_両方の番号を管理先の書き方で書く(kind: str, mark: str) -> None:
    issues = Marked({102: _body(RESTART)})
    issues.mark = mark
    run, moved = {"issue": 201, "environment": "trial-session"}, {"issue": 101, "result": verify_results.PASSED}
    verify_results.copy_result(issues, run, {"issue": 102, "text": RESTART}, moved, CONTEXT)
    assert f"確かめの Issue {mark}201 が {mark}101 の行で確かめた結果を写した" in issues.bodies[102]


@KINDS
def test_確かめのサイクルの失敗の文は管理先の書き方で書き_履歴の名前は変えない(
    main: Path, capsys: pytest.CaptureFixture[str], kind: str, mark: str
) -> None:
    _declare(main, kind)
    run = {"issue": 201, "environment": "e", "rows": [], "state": shape.RUNNING, "retry_at": None, "tries": 0}
    entry = _entry(kind, **{shape.VERIFY: {**verify_plan.new_verify(), "runs": [run]}})
    verify_cycle.settle_verify_launch({"repos": {str(main): entry}}, str(main), 201, "落ちた")
    assert f"確かめの Issue {mark}201 を起動できない: 落ちた" in capsys.readouterr().err
    world: Any = SimpleNamespace(verifying=lambda *_args: False, verify_result=lambda *_args: None)
    verify_cycle._read_verify_ends(world, str(main), entry, entry[shape.VERIFY])
    assert "'#201'" in repr(entry[history.ENDED])


@KINDS
def test_確かめの_AI_へ渡す行と_期待と違った不具合の題は_管理先の書き方で書く(
    main: Path, monkeypatch: pytest.MonkeyPatch, kind: str, mark: str
) -> None:
    _declare(main, kind)
    issues, seen = Marked({30: "本文"}), list[str]()
    issues.mark = mark

    def decide(prompt: str, *_args: Any) -> Any:
        seen.append(prompt)
        return {"rows": []}, spend.Spend(), None

    world = world_mod.World(1)
    monkeypatch.setattr(world, "_issues", lambda _main: issues)
    monkeypatch.setattr(world, "_git", lambda _main: SimpleNamespace(remote_repo=lambda: "o/r"))
    monkeypatch.setattr(world_mod, "Outside", lambda *_args: SimpleNamespace(decide=decide))
    row = {"issue": 12, "text": RESTART, "kind": "check"}
    world.sort_rows(str(main), [row], {})
    world.match_usage(str(main), [row], [])
    assert [f" {mark}12: {RESTART}" in prompt for prompt in seen] == [True, True]
    world.settle_watch(str(main), 30, verify_results.FAILED)
    assert issues.filed[0][0] == f"起きたことで確かめて、期待と違った（{mark}30）"
