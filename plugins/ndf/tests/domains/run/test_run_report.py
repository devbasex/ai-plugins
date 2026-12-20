"""`ndf run --report` の時間の内訳（AI・検査・CI・merge queue・人の回答の待ち・止まり）と、止めた実行の費用（#6070）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import flow, report, upgrade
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
    """`day` の 00:00 に着手し、`minutes` 分後にマージした Issue の記録。"""
    end = f"2026-12-{day}T{minutes // 60:02d}:{minutes % 60:02d}:00+00:00"
    times = [
        {"step": "build", "start": f"2026-12-{day}T00:00:00+00:00", "end": f"2026-12-{day}T00:01:00+00:00", "ok": True},
        {"step": "merge", "start": f"2026-12-{day}T00:01:00+00:00", "end": end, "ok": True},
    ]
    return {**flow.first_record(issue), "status": "done", "pr": issue * 10, "times": times, "usd": usd, "summary": summary}


def test_週ごとにマージした週で分け_前の週と中央値と手戻り率を比べる() -> None:
    stopped = {**_merged(4, "09", 10, 9.0), "status": "stopped"}
    stopped["times"] = stopped["times"][:1]  # マージしていない。最後に終わった工程の週（W50）に入る
    items = [
        report.row(d, "merge")
        for d in (
            _merged(1, "08", 60, 1.0),  # 2026-W50
            _merged(2, "10", 120, 3.0),  # 2026-W50
            _merged(3, "15", 30, 0.5, "Caused-by: #20"),  # 2026-W51
            stopped,
        )
    ]
    weeks = report.per_week(items)
    assert [(w["week"], w["issues"], w["merged"]) for w in weeks] == [("2026-W50", 3, 2), ("2026-W51", 1, 1)]
    assert "change" not in weeks[0]  # 比べる前の週が無い
    assert (weeks[0]["usd"], weeks[0]["lead_seconds_median"], weeks[0]["rework_rate"]) == (13.0, 5400, 0.0)
    assert weeks[1]["compared_with"] == "2026-W50"
    assert weeks[1]["change"] == {"lead_seconds_median": -3600, "usd_median": -1.5, "rework_rate": 1.0}


def test_週ごとの比べはどちらかの週に値が無ければ差を出さない() -> None:
    open_ = _merged(5, "15", 30, 2.0)
    open_["times"] = open_["times"][:1]  # W51 はマージまで通った Issue が無い
    weeks = report.per_week([report.row(_merged(1, "08", 60, 1.0), "merge"), report.row(open_, "merge")])
    assert weeks[1]["merged"] == 0
    assert weeks[1]["change"] == {"lead_seconds_median": None, "usd_median": None, "rework_rate": None}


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
