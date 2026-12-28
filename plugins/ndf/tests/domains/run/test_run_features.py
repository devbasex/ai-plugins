"""`ndf run` の工程をフィーチャートグルで On/Off し、効いた値を記録に残して `--report` で比べる（#6709）。"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow, report, steps
from sample_flag import ENV, flag_fixture  # noqa: F401 flag_fixture は fixture の flag として使う

from .test_run import Fake, _with_phase, drive, run_with_mode

NAME = "issue_digest"
CALLS = ["ask", "check", "pr", "merge", "close"]  # フラグの無い prototype の工程が外を呼ぶ順


@pytest.fixture(autouse=True)
def _no_launch_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV, raising=False)


def _put(repo: Path, value: bool) -> None:
    (repo / ".ndf/settings.json").write_text(json.dumps({"version": 1, "features": {NAME: value}}), encoding="utf-8")


def _drive_flagged(repo: Path, outside: Fake, number: int = 7, digest: Optional[Callable[[flow.Job], None]] = None) -> dict[str, Any]:
    """prototype の工程の `pr` の前と後に、見本のフラグの付いた工程 `digest`・`digest_again` を足して流す。"""

    def act(job: flow.Job, step: Any, failure: Optional[str]) -> None:
        outside.calls.append(step["id"])
        if digest is not None:
            digest(job)

    workflow = flow.load("prototype")
    at = [s["id"] for s in workflow["steps"]].index("pr")
    first, again = ({"id": i, "label": "要約を書く", "run": "digest", "feature": NAME} for i in ("digest", "digest_again"))
    listed = [*workflow["steps"][:at], first, workflow["steps"][at], again, *workflow["steps"][at + 1 :]]
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(number, folder, repo, outside)
    flow.drive(job, {**workflow, "steps": listed}, {**steps.ACTIONS, "digest": act})
    return job.data


def _entry(data: dict[str, Any], step: str) -> dict[str, Any]:
    (found,) = [t for t in data["times"] if t["step"] == step]
    return found


def test_フラグが_On_の工程は通り_効いた値と決めたスコープが記録に残る(flag, repo: Path) -> None:  # noqa: F811
    _put(repo, True)
    outside = Fake(repo)
    data = _drive_flagged(repo, outside)
    assert data["status"] == "done"
    assert outside.calls == ["ask", "check", "digest", "pr", "digest_again", "merge", "close"]
    entry = _entry(data, "digest")
    assert entry["features"] == {NAME: {"value": True, "scope": "repo"}} and "skipped" not in entry
    assert "features" not in _entry(data, "build")  # フラグを引かない工程には残さない


@pytest.mark.parametrize(("env", "scope"), [(None, "default"), ("0", "launch")])
def test_フラグが_Off_の工程は飛ばして次へ進み_効いた値と決めたスコープが記録に残る(
    flag,  # noqa: F811
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: Optional[str],
    scope: str,
) -> None:
    if env is not None:
        _put(repo, True)  # リポジトリの On より、起動ごとの Off が効く
        monkeypatch.setenv(ENV, env)
    outside = Fake(repo)
    data = _drive_flagged(repo, outside)
    assert data["status"] == "done" and outside.calls == CALLS
    entry = _entry(data, "digest")
    assert entry["features"] == {NAME: {"value": False, "scope": scope}}
    assert entry["skipped"] is True  # `--status` が済みと分けて出す


def test_工程の途中で値が変わっても_その工程は始めの値で終え_次の工程から変わる(flag, repo: Path) -> None:  # noqa: F811
    _put(repo, True)
    seen: list[bool] = []

    def turn_off(job: flow.Job) -> None:
        _put(repo, False)
        seen.append(job.feature(NAME))

    outside = Fake(repo)
    data = _drive_flagged(repo, outside, digest=turn_off)
    assert seen == [True]
    assert outside.calls == ["ask", "check", "digest", "pr", "merge", "close"]
    assert _entry(data, "digest_again")["features"][NAME] == {"value": False, "scope": "repo"}


def test_定義のフラグが設定のスキーマに無ければ_飛ばさずに止まる(repo: Path) -> None:
    outside = Fake(repo)
    data = _drive_flagged(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "digest") and f"features.{NAME}" in data["reason"]
    assert outside.calls == ["ask", "check"]


@pytest.mark.parametrize("env", ["0", "1"])
def test_feature_を書いていない工程は_フラグの値によらず同じに流れ_記録にも残さない(
    flag,  # noqa: F811
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    env: str,
) -> None:
    monkeypatch.setenv(ENV, env)
    outside = Fake(repo)
    data = drive(repo, outside)
    assert data["status"] == "done" and outside.calls == CALLS
    assert [t["step"] for t in data["times"]] == [s["id"] for s in flow.load("prototype")["steps"]]
    assert not [t for t in data["times"] if NAME in t.get("features", {})]


def test_report_は_On_と_Off_に分けて集計し_途中で変わった_Issue_と引いていない_Issue_を数えない(
    flag,  # noqa: F811
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    drive(repo, Fake(repo), 5)  # フラグを引かない
    _drive_flagged(repo, Fake(repo), 6)
    _put(repo, True)
    _drive_flagged(repo, Fake(repo), 7)
    _drive_flagged(repo, Fake(repo), 8, digest=lambda job: _put(repo, False))
    monkeypatch.chdir(repo)
    capsys.readouterr()
    assert run_cli.main(["--report"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    features = {i["name"]: {k: v for k, v in i["features"].items() if k == NAME} for i in out["items"]}
    assert features == {
        "#5": {},
        "#6": {NAME: {"value": False, "scope": "default"}},
        "#7": {NAME: {"value": True, "scope": "repo"}},
        "#8": {NAME: {"value": None, "scope": "repo"}},
    }
    on, off = [r for r in out["metrics"]["by_feature"] if r["feature"] == NAME]
    assert (on["feature"], on["value"], on["issues"], on["merged"]) == (NAME, True, 1, 1)
    assert (off["feature"], off["value"], off["issues"], off["merged"]) == (NAME, False, 1, 1)
    assert on["usd_median"] == 0.5 and on["lead_seconds_median"] is not None and on["rework_rate"] == 0.0
    shown = dict(report.COLUMNS)["フラグ"]
    other = "design_first=off"  # 受け入れ条件の見直しの工程が引くフラグ（#7261）
    assert callable(shown) and [shown(i) for i in out["items"]] == [
        other,
        *(f"{other} {NAME}={value}" for value in ("off", "on", "changed")),
    ]


def test_ビギナーモードのフラグは_モードを選ぶ工程の記録に残り_report_で_On_と_Off_に分かれる(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`starter` は工程を強いないので、On でも Off でも同じモードを選び、同じ工程を通る（#7526）。"""
    name = "beginner_mode"
    monkeypatch.setenv("NDF_BEGINNER_STAGE", "starter")
    _with_phase(repo, "initial")
    off, on = Fake(repo), Fake(repo)
    monkeypatch.setenv("NDF_FEATURE_BEGINNER_MODE", "0")
    without = run_with_mode(repo, off, 6)
    monkeypatch.delenv("NDF_FEATURE_BEGINNER_MODE")
    used = run_with_mode(repo, on, 7)
    expected = {"#6": {"value": False, "scope": "launch"}, "#7": {"value": True, "scope": "default"}}
    assert [_entry(d, "mode")["features"] for d in (without, used)] == [{name: expected["#6"]}, {name: expected["#7"]}]
    assert (used["mode"], on.calls) == (without["mode"], off.calls) and used["status"] == "done"
    monkeypatch.chdir(repo)
    capsys.readouterr()
    assert run_cli.main(["--report"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert {i["name"]: i["features"][name] for i in out["items"]} == expected
    rows = [(r["value"], r["issues"], r["merged"]) for r in out["metrics"]["by_feature"] if r["feature"] == name]
    assert rows == [(True, 1, 1), (False, 1, 1)]
