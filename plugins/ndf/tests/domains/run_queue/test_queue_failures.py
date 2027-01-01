"""`ndf supervisor` の外の操作・起動の失敗と、状態の項目の並びの現状固定テスト（#5942）。"""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf.contracts import exit_codes
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import judge_materials, notices, observe, plan, shape
from ndf.domains.queue.shape import initial, new_entry
from ndf.domains.run import detach, record, start_conditions

from .test_queue_plan import FAC, MAIN, MATERIAL, Fake, Marked, _bug, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _broken(*_args: Any, **_kw: Any) -> Any:
    raise RuntimeError("届かない")


def _breaks(world: Fake, monkeypatch: pytest.MonkeyPatch, *names: str) -> Fake:
    for name in names:
        monkeypatch.setattr(world, name, _broken, raising=False)
    return world


def test_判断の実行がすべて失敗しても理由を残し_残りのキューを流す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got = answer(
        close=[{"issue": 5, "why": "done", "evidence": "根拠"}],
        merge=[{"issues": [1, 2], "title": "まとめ", "body": "原因", "evidence": "根拠"}],
        append=[{"issue": 1, "text": "追記"}],
        approvals=[{"issue": 8, "approved": True, "reason": None}],
        ndf_bugs=[{"issue": 7, "title": "不具合", "body": "本文", "evidence": "根拠"}],
        blocked_by=[{"issue": 2, "by": 1}],
        queue=[1, 2, 5],
        release="minor",
    )
    world = _breaks(
        Fake([got]),
        monkeypatch,
        "close",
        "umbrella",
        "append",
        "report_ndf",
        "block",
        "release_scope",
        "next_versions",
        "locks",
        "blocked",
        "usage",
    )
    world.faults = {7}
    state = plan.turn(tmp_path, world, [MAIN])
    assert state["judgments"][-1]["errors"] == [
        "#5 を閉じられない: 届かない",
        "#8 への承認の回答は、承認を待っていないか人の要望が #8 を挙げていないので記録しない",
        "#7 の止まりを NDF の不具合として起票できない: 届かない",
        "#1, #2 をまとめられない: 届かない",
        "#1 の本文に追記できない: 届かない",
        "前のバージョンからの変更の量を測れない: 届かない",
        "次に出るバージョンを読めない: 届かない",
        "#2 の blocked by に #1 を足せない: 届かない",
    ]
    entry = state["repos"][MAIN]
    assert (entry["running"], entry["queue"], entry["blocked"]) == ([1, 2], [5], [])
    assert entry["release_ask"]["since"] is None and entry["release"] is None


def test_原因が_NDF_のコードにあると記録から確かめられない止まりは_判断が不具合と回答しても起票しない(tmp_path: Path) -> None:
    world = Marked({FAC: [answer(queue=[3]), answer(ndf_bugs=[_bug(3)])]})
    plan.turn(tmp_path, world, [FAC])
    world.states[3] = ("stopped", "check", "検査が落ちた")
    state = plan.turn(tmp_path, world)
    assert not [c for c in world.calls if c[0] in ("report_ndf", "umbrella")]
    assert state["judgments"][-1]["errors"] == ["#3 の止まりの原因が NDF のコードにあると記録から確かめられないので、起票しない"]
    entry = state["repos"][FAC]
    assert (entry["blocked"], [s["issue"] for s in entry["stuck"]]) == ([], [3])  # 計画を blocked by で止めず、止まりのまま残す


def test_判断に失敗しても計画は止まらず理由が残る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = plan.turn(tmp_path, _breaks(Fake([]), monkeypatch, "materials"), [MAIN])
    assert state["judgments"][-1]["error"] == "RuntimeError: 届かない"
    assert "answer" not in state["judgments"][-1]


def test_判断が失敗したサイクルの後も_要望_溜めた出来事_基準点は失敗の前のまま(monkeypatch: pytest.MonkeyPatch) -> None:
    world = _breaks(Fake([]), monkeypatch, "judge")
    monkeypatch.setitem(plan._ctx, "world", world)
    monkeypatch.setattr(plan, "paused", lambda _folder: None)
    monkeypatch.setitem(plan._ctx, "folder", Path("/nonexistent"))
    entry = {
        **new_entry(),
        "last": {"commit": "c1", "at": "2026-12-16T00:00:00+00:00", "scope": None},
        shape.UNJUDGED: ["PR 9 がマージされた"],
    }
    wishes = [{"repo": MAIN, "text": "#3 を先に"}]
    state = {**initial(), "repos": {MAIN: entry}, "wishes": wishes}
    seen = {"reasons": ["r"], "metrics": {"commit": "c2"}}
    judged = plan.queue_judge.__wrapped__(MAIN, state, seen)  # type: ignore[attr-defined]
    got = plan.queue_apply.__wrapped__(MAIN, copy.deepcopy(state), seen, judged)  # type: ignore[attr-defined]
    assert got["judgments"][-1]["error"] == "RuntimeError: 届かない"
    assert (got["wishes"], got["repos"][MAIN]["last"], got["repos"][MAIN][shape.UNJUDGED]) == (
        wishes,
        entry["last"],
        ["PR 9 がマージされた"],
    )
    # 失敗の直前に作られた Issue は、次の判断の材料に本文つきで入る
    made = {"updated_at": "2026-12-16T00:05:00Z"}
    assert judge_materials.changed_after(made, got["repos"][MAIN]["last"]["at"])


def test_判断が済めば基準点は材料を読み始めた時刻で_その後に作られた_Issue_は次の判断で本文つき(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world = Fake([answer()])
    created: list[str] = []
    judge = world.judge

    def judging(main: str, materials: Any, prior: Any = None) -> Any:
        created.append(record.now())  # 判断の間に Issue が作られた
        return judge(main, materials)

    monkeypatch.setattr(world, "judge", judging)
    monkeypatch.setitem(plan._ctx, "world", world)
    monkeypatch.setattr(plan, "paused", lambda _folder: None)
    monkeypatch.setitem(plan._ctx, "folder", Path("/nonexistent"))
    monkeypatch.setattr(plan, "read_release_hold", lambda *_a: None)
    monkeypatch.setattr(plan, "read_facts", lambda *_a: None)
    state = {**initial(), "repos": {MAIN: new_entry()}}
    seen = {"reasons": ["r"], "metrics": {"commit": "c2"}}
    judged = plan.queue_judge.__wrapped__(MAIN, state, seen)  # type: ignore[attr-defined]
    got = plan.queue_apply.__wrapped__(MAIN, state, seen, judged)  # type: ignore[attr-defined]
    since = got["repos"][MAIN]["last"]["at"]
    assert since == judged["began"] <= created[0]
    assert judge_materials.changed_after({"updated_at": created[0]}, since)


def test_起動に失敗した_Issue_はキューから止まりへ移る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = plan.turn(tmp_path, _breaks(Fake([answer(queue=[1])]), monkeypatch, "launch"), [MAIN])
    entry = state["repos"][MAIN]
    assert (entry["running"], entry["queue"]) == ([], [])
    assert entry["stuck"] == [{"issue": 1, "state": "launch", "reason": "RuntimeError: 届かない"}]


def test_CI_が落ちて起票もできない間は_直す_Issue_の無いままマージを止める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _breaks(Fake([answer(queue=[1])]), monkeypatch, "umbrella")
    world.red = {"branch": "main", "commit": "c9", "failed": ["test"], "loose": []}
    entry = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    assert entry["base_red"] == {"branch": "main", "commit": "c9", "failed": ["test"], "issue": None}
    assert ("hold_merges", None) in world.calls and entry["running"] == [1]


def test_状態は種類ごとに決まった順と理由で項目を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    entry = {
        "authors": "all",  # 範囲を絞らない（読めていないと、キューの #2 は範囲の外になる）
        "running": [1],
        "queue": [2],
        "stuck": [{"issue": 3, "reason": "検査が落ちた"}],
        "asks": [{"issue": 4, "question": "どちらか"}],
        "verifying": [{"issue": 5, "reason": "残り"}],
        "repeated": [{"kind": "check: 落ちた", "issues": [8, 9]}],
        "answers": [{"issue": 10, "approved": True, "reason": None}, {"issue": 11, "approved": False, "reason": "危ない"}],
        "approvals": [{"issue": 12, "question": "承認するか", "approval": MATERIAL}],
        "release_ask": {"level": "minor", "question": "出すか", "since": "v1", "lines": 3, "pulls": [], "evidence": "値"},
        "auth": {"gh": "切れた"},
    }
    state = {"cycle": 3, "repos": {str(tmp_path): entry}, "wishes": [], "judgments": [], "usd": 1.5}
    monkeypatch.setattr(queue_cli.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-3", "SUCCESS", 3, state))
    assert queue_cli.main(["--status"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert [(i["kind"], i["name"], i["result"], i["reason"]) for i in got["items"]] == [
        ("issue", "#1", "running", None),
        ("issue", "#2", "queued", None),
        ("issue", "#3", "stuck", "検査が落ちた"),
        ("issue", "#4", "asking", "どちらか"),
        ("issue", "#5", "verifying", "残り"),
        ("issue", "#8", "repeated", "同じ失敗: check: 落ちた"),
        ("issue", "#9", "repeated", "同じ失敗: check: 落ちた"),
        ("issue", "#10", "answered", "承認した"),
        ("issue", "#11", "answered", "却下した: 危ない"),
        ("issue", "#12", "asking", "承認するか"),
        ("release", "minor", "asking", "出すか"),
        ("auth", "gh", "auth_stopped", "切れた"),
    ]
    assert {k: v for k, v in got["items"][9]["approval"].items() if k != "links"} == MATERIAL
    assert {k: got["items"][10][k] for k in ("since", "lines", "pulls")} == {"since": "v1", "lines": 3, "pulls": []}
    assert got["items"][11]["attach"] is None
    outlook = {"level": "minor", "reason": "出すか", "judged_at": None, "state": "asking"}
    repo = {
        "repo": str(tmp_path),
        "priority": None,
        "scope": None,
        "authors": "all",
        "assignee": "all",
        "assignee_note": None,
        "outside": 0,
        "outside_why": {},
        "queue": [2],
        "running": [1],
        "themes": [],
        "debts": [],
        "sub_patrols": None,
        "dependencies": None,
        "members_fault": None,
        "comments_left": [],
    }
    repo |= {
        "leaving": False,
        "blocked_total": 0,
        "facts_at": None,
        "next_release": outlook,
        "open_pulls": None,
        "doc_split": None,
        "health": None,
        "token_use": None,
        "doc_patrol": None,
        "setting_patrol": None,
    }
    assert got["metrics"]["repos"] == [repo]
    assert (got["metrics"]["state"], got["metrics"]["stopping"], got["metrics"]["usage"]) == ("running", 0, None)


def test_人への知らせは_リポジトリごとに質問_承認待ち_バージョン_繰り返しの順で_最後に中断の完了を並べる() -> None:
    entry = {
        **new_entry(),
        "asks": [{"issue": 4, "question": "どちらか"}],
        "approvals": [{"issue": 12, "question": "承認するか", "approval": MATERIAL}],
        "release_ask": {"level": "minor", "question": "出すか"},
        "repeated": [{"kind": "check: 落ちた", "issues": [8, 9]}],
    }
    state = {**initial(), "repos": {MAIN: entry}}
    assert notices._notices(state, {"at": 0, "until": None}) == [
        (f"{MAIN}|ask|4", MAIN, "question", "#4", "#4: どちらか（ndf supervisor --source person --ask で回答する）"),
        (f"{MAIN}|approval|12|https://github.com/o/r/pull/9|abc", MAIN, "approval", "#12", "#12: 承認するか"),
        (f"{MAIN}|release|minor|None", MAIN, "approval", "minor", "出すか"),
        (
            f"{MAIN}|repeated|check: 落ちた|#8 #9",
            MAIN,
            "failure",
            "#8",
            "同じ失敗（check: 落ちた）で #8 #9 を流すのをやめた",
        ),
        ("paused", MAIN, "done", "queue", "中断が済んだ。流している ndf run はすべて止まった。ndf supervisor --resume で続ける"),
    ]


def test_人への知らせは_バージョン種別の食い違い_版上げの承認待ちと失敗_人の作業待ちも_リポジトリごとに並べる() -> None:
    # 現状固定（#6171）: 構造を直す前の出力をそのまま期待値にした
    human = {"kind": start_conditions.HUMAN, "text": "実機で確かめる", "met": False}
    waits = [{"issue": 7, "awaiting": [human, {**human, "text": "済んだ", "met": True}]}, {"issue": 9, "awaiting": []}]
    first = {
        **new_entry(),
        "release_mismatch": {"version": "v2.0.0", "text": "種別が違う"},
        "release_run": shape.release_row("minor", shape.WAITING, "承認するか", approval={"pr": "https://x/pull/3", "head": "abc"}),
        "waits": waits,
    }
    second = {**new_entry(), "release_run": shape.release_row("patch", shape.FAILED, "落ちた")}
    state = {**initial(), "repos": {"/a": first, "/b": second}}
    what = "実機で確かめる。済んだ行ごとに、その行の先頭を `- [x]` にする"
    assert notices._notices(state, None) == [
        ("/a|release-mismatch|v2.0.0", "/a", "question", "v2.0.0", "種別が違う"),
        ("/a|release_approval|https://x/pull/3|abc", "/a", "approval", "minor", "承認するか"),
        (f"/a|human|7|{what}", "/a", "human_work", "#7", f"#7 の人の作業待ち: {what}"),
        ("/b|release_failed|落ちた", "/b", "release_failed", "patch", "patch の版上げ（ndf run --release）が失敗した: 落ちた"),
    ]


def test_人への知らせは_まだ問わない承認を除き_足りない変数とやめた群を繰り返しの前後に並べる() -> None:
    # 現状固定（#7110）: 構造を直す前の出力をそのまま期待値にした
    human = {"kind": start_conditions.HUMAN, "text": "実機で確かめる", "met": False}
    entry = {
        **new_entry(),
        "approvals": [{"issue": 12, "question": "承認するか", "approval": MATERIAL, "held": True}],
        "release_run": shape.release_row("minor", shape.WAITING, "承認するか", approval={"pr": "p", "head": "h"}, held=True),
        "waits": [{"issue": 7, "awaiting": [human]}],
        "verify_cycle": {"missing_env": {"staging": ["A", "B"]}},
        "repeated": [{"kind": "落ちた", "issues": [8]}],
        "ab_stops": [{"arm": "resume", "reason": "高い"}],
    }
    got = notices._notices({**initial(), "repos": {MAIN: entry}}, None)
    assert [row[0] for row in got] == [
        f"{MAIN}|human|7|実機で確かめる。済んだら、その行の先頭を `- [x]` にするか、本文の `## 進行` に結果を書く",
        f"{MAIN}|needs_env|staging|A,B",
        f"{MAIN}|repeated|落ちた|#8",
        f"{MAIN}|ab|resume",
    ]
    text = "確かめの環境 staging の行を待たせている: 手段が無い（足りない環境変数: A, B）。変数を渡せば次の確かめで流す"
    assert got[1][1:] == (MAIN, "human_work", "staging", text)
    assert got[3][1:] == (MAIN, "failure", "resume", "A/B テストの群 resume をやめ、残りを fresh に割り当てる: 高い")


def test_人への知らせは_足りない変数_やめた_AI_呼び出し_走査の案内_繰り返しの順に並べる(monkeypatch: pytest.MonkeyPatch) -> None:
    # 現状固定（#7499）: 構造を直す前の出力をそのまま期待値にした
    failure = {"material": "m1", "count": 99, "reason": "落ちた", "next_at": None}
    entry = {
        **new_entry(),
        "verify_cycle": {"missing_env": {"staging": ["A"]}, "ai_failures": {"sort": failure}},
        "repeated": [{"kind": "落ちた", "issues": [8]}],
    }
    monkeypatch.setattr("ndf.domains.queue.ticket_target.scan_hint", lambda _main: "走査の案内")
    got = notices._notices({**initial(), "repos": {MAIN: entry}}, None)
    assert [row[:4] for row in got] == [
        (f"{MAIN}|needs_env|staging|A", MAIN, "human_work", "staging"),
        (f"{MAIN}|verify-ai|sort|m1", MAIN, "failure", "sort"),
        (f"{MAIN}|ticket-scan", MAIN, "human_work", "issues.redmine.filter"),
        (f"{MAIN}|repeated|落ちた|#8", MAIN, "failure", "#8"),
    ]


def test_人への知らせは_質問_承認_バージョン_人の作業_確かめ_走査_依存_繰り返し_やめた群の順に並べる(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 現状固定（#7811）: 構造を直す前の出力をそのまま期待値にした
    human = {"kind": start_conditions.HUMAN, "text": "実機で確かめる", "met": False}
    entry = {
        **new_entry(),
        "asks": [{"issue": 4, "question": "どちらか"}],
        "approvals": [{"issue": 12, "question": "承認するか", "approval": MATERIAL}],
        "release_ask": {"level": "minor", "question": "出すか"},
        "waits": [{"issue": 7, "awaiting": [human]}],
        "verify_cycle": {"missing_env": {"staging": ["A"]}},
        "repeated": [{"kind": "落ちた", "issues": [8]}],
        "ab_stops": [{"arm": "resume", "reason": "高い"}],
    }
    monkeypatch.setattr("ndf.domains.queue.ticket_target.scan_hint", lambda _main: "走査の案内")
    monkeypatch.setattr("ndf.domains.queue.dependency_patrol.left_out_notices", lambda _main, _entry: [("依存のキー", "npm", "外した")])
    got = notices._notices({**initial(), "repos": {MAIN: entry}}, None)
    assert [(row[0].removeprefix(f"{MAIN}|").split("|")[0], row[2], row[3]) for row in got] == [
        ("ask", "question", "#4"),
        ("approval", "approval", "#12"),
        ("release", "approval", "minor"),
        ("human", "human_work", "#7"),
        ("needs_env", "human_work", "staging"),
        ("ticket-scan", "human_work", "issues.redmine.filter"),
        ("依存のキー", "human_work", "npm"),
        ("repeated", "failure", "#8"),
        ("ab", "failure", "resume"),
    ]
    assert got[6] == ("依存のキー", MAIN, "human_work", "npm", "外した")


def test_判断の出力は材料のうち計画へ写す項目を持ち_材料に無い項目は持たない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)  # 判断の行を書く先。ほかのテストが残した値に頼らない
    noted = {"verifying": [{"issue": 5, "reason": "残り"}], "rules": {"approval": {}}, "repo": "o/r", "foreign": [{"issue": 6}]}
    for materials in ({}, noted):
        world = Fake([answer()])
        world.materials = lambda *_a, got=materials: {**got, "reasons": []}  # type: ignore[method-assign]
        monkeypatch.setitem(plan._ctx, "world", world)
        state = {**initial(), "repos": {MAIN: new_entry()}}
        got = plan.queue_judge.__wrapped__(MAIN, state, {"reasons": [], "metrics": {}})  # type: ignore[attr-defined]
        assert {
            k: v for k, v in got.items() if k not in ("answer", "usd", "usd_metered", "tokens", "began", "shown", "humans")
        } == materials


def test_共有するものを読めなければ_理由を標準エラーに出し_前の値のまま続ける(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {
        **new_entry(), "queue": [1], "locked": [{"issue": 3, "machine": "b"}], "blocked": [4],
        "facts": [{"issue": 1}], "facts_at": "前", "authors": "all", "in_scope": [1], "outside_why": {"scope": [2]},
    }  # fmt: skip
    entry = copy.deepcopy(before)
    broken = ("locks", "blocked", "watch_rows", "issue_facts", "in_scope", "theme_rows", "open_pulls", "run_rows", "judge_counts")
    world = _breaks(Fake([]), monkeypatch, *broken)
    assert observe.observe_repo(world, MAIN, entry, None) == []
    assert entry == {**before, "owned_here": []}
    assert capsys.readouterr().err.splitlines() == [
        "ロックを読めない: 届かない",
        "Issue の依存を読めない: 届かない",
        f"{MAIN} の確かめのサイクル: 切り出した Issue の番号を読めない: RuntimeError: 届かない",
        "Issue の題と blocked by を読めない: 届かない",
        "流してよい範囲の Issue を読めない: 届かない",
        "テーマを読めない: 届かない",
        "A/B テストの群の集計を読めない: 届かない",
        "判断の比べ方の記録を数えられない: 届かない",
        "開いている PR を読めない: 届かない",
    ]


def test_流している_Issue_が無ければ_ndf_run_の記録を読まない(monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.queue import world as outside

    monkeypatch.setattr(outside.report, "progress_rows", lambda *_args: pytest.fail("空の番号ですべての記録を読まない"))
    world = outside.World(1)
    assert (world.run_states(MAIN, []), world.newer_version(MAIN, [])) == ({}, None)


def test_detach_は起動したセッションの行と次の待ちを返し_起動できなければ理由で止まる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(detach, "tmux_missing", lambda environ: None)
    monkeypatch.setattr(detach, "start_detached", lambda *_args, **_kw: detach.Launched("始めた", detach.Session("ndf-run-a-1", [])))
    assert queue_cli.main(["--detach"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["summary"], out["metrics"], out["next"]["argv"][1:3]) == ("始めた", {}, ["supervisor", "--wait"])
    assert [(i["kind"], i["name"], i["result"]) for i in out["items"]] == [("session", "ndf-run-a-1", "started")]
    monkeypatch.setattr(detach, "start_detached", lambda *_args, **_kw: detach.Launched("作れない"))
    assert queue_cli.main(["--detach"]) == exit_codes.code_of("precondition")
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (out["cause"]["detail"], "next" in out) == ("作れない", False)


def test_必須のチェックが現れない止まりは失敗に数えず_回数までは続きから流し直し_超えたら判断に渡す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1]), answer()])
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = (shape.CHECK_MISSING, "merge", "#9 の必須のチェック e2e が現れない")
    for tries in (1, 2):  # 回数は 2
        world.calls.clear()
        entry = plan.turn(tmp_path, world)["repos"][MAIN]
        assert world.calls == [("launch", 1)]  # 判断を回さない
        assert (entry["running"], entry["stuck"], entry[shape.RETRIED]) == ([1], [], [1] * tries)
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert ("judge" in [c[0] for c in world.calls], [s["issue"] for s in entry["stuck"]]) == (True, [1])
    assert (entry["failures"], entry["repeated"], entry["running"], entry[shape.RETRIED]) == ({}, [], [], [])


def test_スロットを待つ間の読み直しは_流し直しの回数に数えない() -> None:
    world = Fake([])
    world.states[1] = (shape.CHECK_MISSING, "merge", "現れない")
    entry = {**new_entry(), "running": [1]}
    for _ in range(4):  # 回数（2）を超えて読み直す
        assert observe.observe_repo(world, MAIN, entry, None) == []
    assert (entry["again"], entry[shape.RETRIED], entry["stuck"]) == ([1], [1], [])
    assert entry[shape.PATROL] == [1]  # 見回りで流し直す続きは、スロットの空きを待たない（#6098）


def test_種類の違う_Issue_は流し続ける(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3])] + [answer(queue=[1, 2, 3])] * 3, concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "check", "pytest が見つからない")
    world.states[2] = ("stopped", "review", "pytest が見つからない")  # 工程が違えば別の種類
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert not any(c[0] == "umbrella" for c in world.calls)
    assert entry["repeated"] == []
    assert sorted(entry["running"] + entry["queue"]) == [1, 2, 3]  # 止まった Issue も実行し直す・ほかの Issue も流す


def test_時刻と所要時間だけが違う理由の止まりは同じ失敗と数え_回数で流すのをやめる(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3])] + [answer(queue=[1, 2, 3])] * 2, concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "pr", "\x1b[90m11:00PM\x1b[0m INF scanned ~4597603 bytes (4.60 MB) in 94.4ms")
    world.states[2] = ("stopped", "pr", "\x1b[90m11:07PM\x1b[0m INF scanned ~4597611 bytes (4.61 MB) in 101ms")  # 回数は 2
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [r["issues"] for r in entry["repeated"]] == [[1, 2]]
    assert 1 not in entry["queue"] + entry["running"] and 2 not in entry["queue"] + entry["running"]
