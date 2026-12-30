"""`ndf run --report` の時間の内訳（AI・検査・CI・merge queue・人の回答の待ち・止まり）と、止めた実行の費用（#6070）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.records.usage_decide import Usage
from ndf.domains.run import flow, report, reverts, spend, upgrade
from ndf.domains.run.outside import Answer, Failed
from ndf.domains.run.spend import Spend

from .test_run import Fake, drive


def _t(step: str, start: str, end: str, **more: Any) -> dict[str, Any]:
    return {"step": step, "start": f"2026-12-14T00:{start}+00:00", "end": f"2026-12-14T00:{end}+00:00", "ok": True, **more}


def test_時間の内訳は工程を分類し_工程の間の空きを人の回答の待ちと止まりに分ける() -> None:
    times = [
        _t("build", "00:00", "10:00"),  # AI 10 分
        _t("check", "10:00", "12:00"),  # 検査 2 分
        _t("pr", "15:00", "16:00"),  # 止まり 3 分・その他 1 分
        _t("approve_merge", "16:00", "16:00", held=True),  # 回答を待って止まった
        _t("approve_merge", "26:00", "26:00"),  # 人の回答の待ち 10 分
        _t("merge", "26:00", "36:00", queued="2026-12-14T00:30:00+00:00"),  # CI 4 分・merge queue 6 分
        {"step": "close", "start": "2026-12-14T00:37:00+00:00", "end": None, "ok": False},  # 止まり 1 分。終わっていない工程は数えない
    ]
    got = report.breakdown(times)
    assert got == {"ai": 600, "check": 120, "ci": 240, "queue": 360, "human": 600, "stopped": 240, "other": 60}


def test_report_は止めた実行の費用と時間の内訳とバージョンごとの集計を出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    class Killed(Fake):
        def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
            raise Failed("AI の呼び出しに失敗した: 止めた", spent=Spend(5.0, 5.0))  # 止めて結果を読めなかった AI

    stopped = drive(repo, Killed(repo), 8)
    assert (stopped["status"], stopped["usd"], stopped["usd_estimated"]) == ("stopped", 5.0, 5.0)  # 費用を 0 にしない
    assert drive(repo, Fake(repo), 7)["status"] == "done"
    folder = repo / ".ndf/run"
    legacy = {"issue": 5, "status": "done", "pr": 50, "usd": 2.0, "repairs": 0, "times": [_t("build", "00:00", "05:00")]}
    (folder / "5.json").write_text(json.dumps(legacy))  # JSON のファイルに記録していた前の形の記録
    monkeypatch.chdir(repo)
    assert run_cli.main(["--report"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    items = {i["name"]: i for i in out["items"]}
    assert set(items) == {"#5", "#7", "#8"}
    assert (items["#5"]["breakdown"]["ai"], items["#5"]["version"]) == (300, None)
    assert set(items["#7"]["breakdown"]) == set(report.KINDS) and items["#7"]["version"] == upgrade.OWN_VERSION
    assert (out["metrics"]["stopped"], out["metrics"]["stopped_usd"], out["metrics"]["usd_estimated"]) == (1, 5.0, 5.0)
    assert out["metrics"]["breakdown_seconds"]["ai"] >= 300
    versions = {v["version"]: v for v in out["metrics"]["by_version"]}
    assert (versions[None]["issues"], versions[upgrade.OWN_VERSION]["issues"]) == (1, 2)
    assert versions[upgrade.OWN_VERSION]["stopped_usd"] == 5.0
    assert sum(w["issues"] for w in out["metrics"]["by_week"]) == 3  # 週ごとの比べも同じ口から出る（#6304）


def test_マージの工程はマージされるのを待ち始めた時刻を残し_内訳で_merge_queue_に分ける(repo: Path) -> None:
    class Queued(Fake):
        def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> Optional[str]:
            super().merge(pr, head, checks, seconds, interval, method)
            return "2026-12-14T00:00:00+00:00"

    data = drive(repo, Queued(repo))
    [merged] = [t for t in data["times"] if t["step"] == "merge"]
    assert merged["queued"] == "2026-12-14T00:00:00+00:00"
    assert all(t["version"] == upgrade.OWN_VERSION for t in data["times"])


def test_Outside_の_merge_はマージされるのを待ち始めた時刻を返す(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from ndf.domains.run.outside import Outside

    hub = SimpleNamespace(
        pull=lambda pr: SimpleNamespace(merged=False, head_sha="h"),
        in_merge_queue=lambda pr: True,  # merge queue に入っている
    )
    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    monkeypatch.setattr(out, "_await_queue", lambda *a: None)
    assert out.merge(70, "h", [], 60, 1) is not None
    hub.pull = lambda pr: SimpleNamespace(merged=True, head_sha="h")
    assert out.merge(70, "h", [], 60, 1) is None  # もうマージされていれば待たない


def _merged(issue: int, day: str, minutes: int, usd: float, summary: str = "") -> dict[str, Any]:
    """`day` の 00:00 に着手し、1 分後に PR を出し、`minutes` 分後にマージした Issue の記録（PR の番号は Issue の番号の 10 倍）。"""
    end = f"2026-12-{day}T{minutes // 60:02d}:{minutes % 60:02d}:00+00:00"
    times = [
        {"step": "build", "start": f"2026-12-{day}T00:00:00+00:00", "end": f"2026-12-{day}T00:00:30+00:00", "ok": True},
        {"step": "pr", "start": f"2026-12-{day}T00:00:30+00:00", "end": f"2026-12-{day}T00:01:00+00:00", "ok": True},
        {"step": "merge", "start": f"2026-12-{day}T00:01:00+00:00", "end": end, "ok": True},
    ]
    return {**flow.first_record(issue), "status": "done", "pr": issue * 10, "times": times, "usd": usd, "summary": summary}


def _rows(*records: dict[str, Any], reverted: Optional[dict[int, list[str]]] = None) -> list[dict[str, Any]]:
    """記録を集計の行にし、取り消された PR（番号 → 取り消したもの）を添える。"""
    return reverts.with_reverts([report.row(d, "merge") for d in records], reverted or {})


def test_週ごとにマージした週で分け_前の週と中央値と手戻り率と取り消しを比べる() -> None:
    stopped = {**_merged(9, "09", 10, 9.0), "status": "stopped"}
    stopped["times"] = stopped["times"][:1]  # マージしていない。最後に終わった工程の週（W50）に入る
    items = _rows(
        _merged(1, "08", 60, 1.0),  # 2026-W50
        _merged(2, "09", 120, 3.0),  # 2026-W50
        _merged(3, "10", 90, 2.0),  # 2026-W50
        stopped,
        _merged(4, "15", 30, 0.5, "Caused-by: #20"),  # 2026-W51
        _merged(5, "16", 40, 1.0),  # 2026-W51
        _merged(6, "17", 50, 2.0),  # 2026-W51
        reverted={50: ["#70"]},
    )
    weeks = report.per_week(items)
    assert [(w["week"], w["issues"], w["merged"]) for w in weeks] == [("2026-W50", 4, 3), ("2026-W51", 3, 3)]
    assert "change" not in weeks[0]  # 比べる前の週が無い
    first = weeks[0]
    assert (first["usd"], first["lead_seconds_median"], first["pr_to_merge_seconds_median"]) == (15.0, 5400, 5340)
    assert (first["rework_rate"], first["reverted"], first["reverted_rate"]) == (0.0, 0, 0.0)
    assert weeks[1]["compared_with"] == "2026-W50"
    assert weeks[1]["change"] == {
        "lead_seconds_median": -3000,
        "pr_to_merge_seconds_median": -3000,
        "usd_median": -1.0,
        "rework_rate": 0.3333,
        "reverted_rate": 0.3333,
    }


def test_時間が縮んでも取り消しが増えた週は改善として扱わない() -> None:
    before = [_merged(n, "08", 120, 1.0) for n in (1, 2, 3)]
    after = [_merged(n, "15", 30, 1.0) for n in (4, 5, 6)]
    faster = report.per_week(_rows(*before, *after))
    assert faster[1]["change"]["lead_seconds_median"] < 0 and faster[1]["improved"] is True
    reverted = report.per_week(_rows(*before, *after, reverted={40: ["#90"]}))
    assert reverted[1]["change"]["lead_seconds_median"] < 0 and reverted[1]["change"]["reverted_rate"] > 0
    assert reverted[1]["improved"] is False


def test_週ごとの比べはどちらかの週に値が無ければ差を出さない() -> None:
    open_ = _merged(5, "15", 30, 2.0)
    open_["times"] = open_["times"][:1]  # W51 はマージまで通った Issue が無い
    weeks = report.per_week(_rows(*(_merged(n, "08", 60, 1.0) for n in (1, 2, 3)), open_))
    assert weeks[1]["merged"] == 0
    assert set(weeks[1]["change"].values()) == {None} and weeks[1]["improved"] is False


def test_マージした_Issue_が少ない週は比べられないので差を空にする() -> None:
    few = [_merged(n, "15", 30, 0.5) for n in range(4, 4 + report.COMPARABLE - 1)]
    weeks = report.per_week(_rows(*(_merged(n, "08", 60, 1.0) for n in (1, 2, 3)), *few))
    assert weeks[1]["merged"] == report.COMPARABLE - 1 and weeks[1]["lead_seconds_median"] == 1800  # 値は出す
    assert set(weeks[1]["change"].values()) == {None} and weeks[1]["improved"] is False


def test_バージョンごとにも_PR_を出してからマージまでの中央値と取り消しの数と割合が並ぶ() -> None:
    old, new = _merged(1, "08", 60, 1.0), _merged(2, "08", 30, 1.0)
    old["times"][-1]["version"], new["times"][-1]["version"] = "1.0.0", "1.1.0"
    got = {v["version"]: v for v in report.per_version(_rows(old, new, reverted={20: ["#30"]}))}
    assert (got["1.0.0"]["pr_to_merge_seconds_median"], got["1.0.0"]["reverted"], got["1.0.0"]["reverted_rate"]) == (3540, 0, 0.0)
    assert (got["1.1.0"]["pr_to_merge_seconds_median"], got["1.1.0"]["reverted"], got["1.1.0"]["reverted_rate"]) == (1740, 1, 1.0)


def test_履歴を読めなければ取り消しを_0_とせず分からないとする() -> None:
    items = reverts.with_reverts([report.row(_merged(1, "08", 60, 1.0), "merge")], None)
    assert items[0]["reverted_by"] is None
    assert (report.medians(items)["reverted"], report.medians(items)["reverted_rate"]) == (None, None)


def test_マージまで通った_Issue_が無い集計は数を_0_にし_中央値と割合を分からないとする() -> None:
    """現状固定（#6846）: 項目の並びも `ndf run --report` の出力の順になる。"""
    building = _merged(1, "08", 60, 1.0, "Caused-by: #20")
    building["times"] = building["times"][:1]
    for items in ([], _rows(building, reverted={10: ["#30"]})):
        assert list(report.medians(items).items()) == [
            ("merged", 0),
            ("lead_seconds_median", None),
            ("pr_to_merge_seconds_median", None),
            ("usd_median", None),
            ("rework", 0),
            ("rework_rate", None),
            ("reverted", None),
            ("reverted_rate", None),
        ]


def test_中央値は偶数の件数なら真ん中の_2_件の平均で_PR_の時刻の無い_Issue_を_PR_からの時間に数えない() -> None:
    """現状固定（#6846）。"""
    no_pr = _merged(2, "08", 61, 1.00005)
    no_pr["times"] = [t for t in no_pr["times"] if t["step"] != "pr"]
    no_pr["times"][-1]["end"] = "2026-12-08T01:01:01+00:00"
    got = report.medians(_rows(_merged(1, "08", 60, 2.0, "Caused-by: #20"), no_pr))
    assert (got["merged"], got["lead_seconds_median"], got["pr_to_merge_seconds_median"]) == (2, 3630.5, 3540)
    assert (got["usd_median"], got["rework"], got["rework_rate"]) == (1.5, 1, 0.5)


@pytest.mark.parametrize(
    ("steps", "lead", "to_merge", "week"),
    [
        (("build", "pr", "merge"), 3600, 3540, "2026-W50"),
        (("build", "merge"), 3600, None, "2026-W50"),
        (("build", "pr"), None, None, "2026-W50"),  # マージまで通っていなければ最後に終わった工程の週
        ((), None, None, None),
    ],
)
def test_1_行の着手からマージまでの時間と週は通った工程だけから決まる(
    steps: tuple[str, ...], lead: Optional[int], to_merge: Optional[int], week: Optional[str]
) -> None:
    """現状固定（#6846）: 落ちたマージと終わっていない工程は、時間にも週にも数えない。"""
    data = _merged(1, "08", 60, 1.0)
    running = {"step": "check", "start": "2026-12-15T00:00:00+00:00", "end": None, "ok": False}
    data["times"] = [*(t for t in data["times"] if t["step"] in steps), running]
    got = report.row(data, "merge")
    assert (got["lead_seconds"], got["pr_to_merge_seconds"], got["week"]) == (lead, to_merge, week)
    failed = [{**t, "ok": t["ok"] and t["step"] != "merge"} for t in data["times"]]
    assert report.row({**data, "times": failed}, "merge")["lead_seconds"] is None


def test_取り消しは_revert_の連なりの奇数段目だけを数え_出し直しを取り消しにしない() -> None:
    commits = [
        ("d" * 40, f'Revert "Revert "機能 (#10)" (#11)" (#12)\n\nThis reverts commit {"b" * 40}.'),  # 出し直し
        ("c" * 40, "直し (#20)"),
        ("b" * 40, 'Revert "機能 (#10)" (#11)\n\nReverts o/r#10'),  # GitHub の revert の PR
        ("a" * 40, "機能 (#10)"),
        ("e" * 40, f'Revert "直し (#20)"\n\nThis reverts commit {"c" * 12}.'),  # PR を通さない git revert
    ]
    assert reverts.reverted(commits) == {10: ["#11"], 20: ["e" * 12]}


def test_report_は_PR_を取り消したコミットを履歴から見つけてその_Issue_に結ぶ(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    from .conftest import git

    folder = repo / ".ndf/run"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "1.json").write_text(json.dumps({**_merged(1, "08", 60, 1.0), "repairs": 0}))  # PR #10
    (repo / "a.txt").write_text("1\n")
    git(repo, "commit", "-am", "機能 (#10)")
    git(repo, "revert", "--no-edit", "HEAD")
    git(repo, "push", "origin", "HEAD:main")
    monkeypatch.chdir(repo)
    assert run_cli.main(["--report", "1"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    [item] = out["items"]
    assert item["reverted_by"] == [git(repo, "rev-parse", "HEAD").strip()[:12]] and item["pr_to_merge_seconds"] == 3540
    assert (out["metrics"]["reverted"], out["metrics"]["reverted_rate"], out["metrics"]["pr_to_merge_seconds_median"]) == (1, 1.0, 3540)
    assert out["metrics"]["by_week"][0]["reverted"] == 1 and out["metrics"]["by_version"][0]["reverted"] == 1
    assert "repo" in out["metrics"]  # 記録はリポジトリごとに持ち、全体の値がそのリポジトリの値になる


def test_report_は課題発見が起票した_Issue_を観点ごとに数え_読めなければ知らせて集計は出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli
    from ndf.domains.run import discovered

    asked: list[tuple[str, dict]] = []

    class Hub:
        repo = "o/r"

        def __init__(self, *_args: object) -> None:
            pass

        def pages(self, path: str, query: dict) -> list[dict]:
            asked.append((path, query))
            body = "本文\n\n## 課題発見（ndf discover。観点: 非機能）\n"
            return [
                {"body": body, "state": "closed", "state_reason": "completed"},
                {"body": body, "state": "open", "state_reason": None},
            ]

    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda _self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", Hub)
    assert run_cli.main(["--report"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    got = {r["aspect"]: r for r in out["metrics"]["discovered"]}
    shown = got["nonfunctional"]
    assert (shown["completed"], shown["open"], shown["total"], shown["completed_rate"]) == (1, 1, 2, 0.5)
    assert asked == [("/repos/o/r/issues", {"state": "all", "labels": discovered.LABEL})]

    def unreadable(_self: object, _path: str, _query: dict) -> list[dict]:
        raise run_cli.github.GitHubError("HTTP 401")

    monkeypatch.setattr(Hub, "pages", unreadable)
    assert run_cli.main(["--report"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert "discovered" not in out["metrics"] and "HTTP 401" in out["warnings"][0] and "issues" in out["metrics"]


def _asked(step: str, version: str, *replies: tuple[int, Optional[int]]) -> dict[str, Any]:
    """AI を呼んだ工程の記録。`replies` は呼び出しごとの（新しく読ませた量, 応答の回数）。"""
    spents = [Spend(1.0, tokens=Usage(0, 10, read, 5), turns=turns or 0) for read, turns in replies]
    total = sum(spents, Spend())
    calls = [spend.call_record(s, "2026-12-14T00:05:00+00:00") for s in spents]
    return _t(step, "00:00", "10:00", version=version, **{flow.STEP_SPENT: spend.charged(None, total), flow.AI_CALLS: calls})


def _used(issue: int, *times: dict[str, Any]) -> dict[str, Any]:
    return report.row({**flow.first_record(issue), "times": list(times)}, "merge")


def test_工程ごとの使用量を_工程別とバージョン別に_読ませた量の多い順で出す() -> None:
    items = [
        _used(1, _asked("docs", "12.14.0", (100, 3)), _asked("build", "12.14.0", (200, 5), (50, 2)), _t("check", "10:00", "11:00")),
        _used(2, _asked("build", "12.15.0", (90, 4))),
    ]
    steps = report.per_step(items, ("step",))
    assert [(s["step"], s["issues"], s["runs"], s["calls"], s["turns"], s["new_read_median"]) for s in steps] == [
        ("build", 2, 2, 3, 11, 170),
        ("docs", 1, 1, 1, 3, 100),
    ]
    assert (steps[0]["tokens"]["cache_creation_input_tokens"], steps[0]["tokens"]["output_tokens"], steps[0]["usd"]) == (340, 30, 3.0)
    versions = report.per_step(items, ("version", "step"))
    assert [(v["version"], v["step"], v["calls"]) for v in versions] == [
        ("12.14.0", "build", 2),
        ("12.14.0", "docs", 1),
        ("12.15.0", "build", 1),
    ]


def test_応答の回数を記録していない工程は_0_でなく空にする() -> None:
    old = _asked("build", "12.14.0", (100, 1))
    del old[flow.AI_CALLS]  # 呼び出しごとの記録を足す前のバージョンの記録
    [got] = report.per_step([_used(1, old)], ("step",))
    assert (got["runs"], got["calls"], got["turns"], got["new_read_median"]) == (1, None, None, 100)
    [got] = report.per_step([_used(1, _asked("build", "12.15.0", (100, None)))], ("step",))
    assert (got["calls"], got["turns"]) == (1, None)


def test_呼び出しごとの使用量を工程の記録に残し_report_に出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    class Counted(Fake):
        def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
            return super().ask(prompt, worktree, step, env)._replace(spent=Spend(1.0, tokens=Usage(1, 2, 30, 4), turns=6))

    data = drive(repo, Counted(repo), 7)
    [build] = [t for t in data["times"] if t["step"] == "build"]
    [call] = build[flow.AI_CALLS]
    assert (call["turns"], call["tokens"]["cache_creation_input_tokens"], call["tokens"]["output_tokens"]) == (6, 30, 2)
    monkeypatch.chdir(repo)
    assert run_cli.main(["--report"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    [step] = [s for s in out["metrics"]["by_step"] if s["step"] == "build"]
    assert (step["calls"], step["turns"], step["new_read_median"]) == (1, 6, 31)
    assert {s["version"] for s in out["metrics"]["by_version_step"]} == {upgrade.OWN_VERSION}
    assert out["items"][0]["step_usage"]


def test_原因の_PR_は行の先頭の_Caused_by_だけを読む() -> None:
    assert report.causes("直した\nCaused-by: #12\nCaused-by: #34 \n本文の中の Caused-by: #56") == [12, 34]
    assert report.causes("") == []


def test_マージまで通っていない_Issue_は時間を出さない(repo: Path) -> None:
    outside = Fake(repo)
    outside.merge_errors = [Failed("CI が終わらない")]
    row = report.row(drive(repo, outside), "merge")
    assert (row["lead_seconds"], row["result"]) == (None, "stopped")
    assert report.release_note([row], [70]) == ""
