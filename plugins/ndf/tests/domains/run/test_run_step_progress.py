"""`ndf run --status <番号>` の工程ごとの経過と、失敗した工程の出力の末尾（#5999）。"""

from __future__ import annotations

import json
import os
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf import process_start
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow, step_progress, steps
from ndf.domains.run.ai import KEPT_TAIL

from .test_run import Fake, _with_phase


def _run(repo: Path, outside: Fake, number: int = 7) -> flow.Job:
    folder = repo / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(number, folder, repo, outside)
    flow.run(job, steps.choose_mode, steps.ACTIONS)
    return job


def _status(capsys: pytest.CaptureFixture[str], *numbers: str) -> list[dict[str, Any]]:
    capsys.readouterr()
    assert run_cli.main(["--status", *numbers]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["status"] == "ok"
    return out["items"]


def _states(item: dict[str, Any]) -> dict[str, str]:
    return {s["id"]: s["state"] for s in item["step_progress"]}


def _time(step: str, start: int, end: Optional[int], ok: bool = True, **marks: bool) -> dict[str, Any]:
    at = [None if m is None else f"2026-12-14T00:{m:02d}:00+00:00" for m in (start, end)]
    return {"step": step, "start": at[0], "end": at[1], "ok": ok, **marks}


def _rows(step: Optional[str], times: list, state: str = "running", mode: str = "prototype", **values: Any) -> dict[str, dict[str, Any]]:
    data = {**flow.first_record(7), "mode": mode, "step": step, "times": times, **values}
    return {r["id"]: r for r in step_progress.step_rows(data, state, datetime(2026, 12, 14, 0, 30, tzinfo=timezone.utc))}


def test_済みの_Issue_は工程の並びと状態と秒を返し_することの無かった工程は省いたと出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.failing = 1  # 検査が 1 回落ちて直す
    _run(repo, outside)
    monkeypatch.chdir(repo)
    (item,) = _status(capsys, "7")
    assert _states(item) == {
        "mode": "done", "review_criteria": "done", "split": "done", "prepare": "done", "build": "done", "split_built": "skipped", "check": "done", "fix": "done",
        "need_review": "done", "review": "skipped", "docs": "skipped", "read_guides": "skipped", "check_docs": "skipped", "review_docs": "skipped",
        "pr": "done", "approve_merge": "skipped", "merge": "done", "deploy": "skipped", "close": "done",
    }  # fmt: skip
    assert list(_states(item)) == [
        "mode", "review_criteria", "split", "prepare", "build", "split_built", "check", "fix", "need_review", "review", "docs", "read_guides", "check_docs", "review_docs", "pr",
        "approve_merge", "merge", "deploy", "close",
    ]  # fmt: skip
    rows = {s["id"]: s for s in item["step_progress"]}
    assert (rows["check"]["retries"], rows["build"]["retries"], rows["check"]["label"]) == (1, 0, "検査を流す")
    assert all(isinstance(s["seconds"], int) and s["started_at"] for s in rows.values())
    assert not any("output" in s for s in rows.values())  # 直って通った工程の出力は残さない


def test_失敗した検査の出力の末尾を_秘密を伏せ_上限で切ったと分かる形で返す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _with_phase(repo, "initial")
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0"
    outside = Fake(repo)
    said = ["短い失敗"]
    monkeypatch.setattr(outside, "command", lambda *a, **k: said[0])
    _run(repo, outside, 8)
    said[0] = "x" * KEPT_TAIL + f"\nログに {token}\n最後の行"
    _run(repo, outside, 7)
    monkeypatch.chdir(repo)
    (item,) = _status(capsys, "7")
    states = _states(item)
    assert (item["result"], states["check"], states["fix"], states["pr"]) == ("stopped", "failed", "done", "pending")
    check = next(s for s in item["step_progress"] if s["id"] == "check")
    assert (check["retries"], check["output"]["truncated"], len(check["output"]["text"])) == (3, True, KEPT_TAIL)
    assert check["output"]["text"].endswith("\n最後の行") and token not in check["output"]["text"]
    (short,) = _status(capsys, "8")
    output = next(s for s in short["step_progress"] if s["id"] == "check")["output"]
    assert output["truncated"] is False and output["text"].endswith("短い失敗")


def test_承認待ちの_Issue_は承認の工程が待ちで_後の工程は未着手(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _with_phase(repo, "early")
    job = _run(repo, Fake(repo))
    monkeypatch.chdir(repo)
    (item,) = _status(capsys, "7")
    rows = {s["id"]: s for s in item["step_progress"]}
    assert item["result"] == "waiting"
    assert [rows[i]["state"] for i in ("write_design", "approve_merge", "merge", "close")] == ["done", "waiting", "pending", "pending"]
    assert (rows["merge"]["started_at"], rows["merge"]["seconds"], rows["approve_merge"]["retries"]) == (None, None, 0)
    flow.answer(job, False, "章が足りない")
    job = _run(repo, Fake(repo))  # 却下で実装からやり直し、もう一度承認で止まる
    (item,) = _status(capsys, "7")
    rows = {s["id"]: s for s in item["step_progress"]}
    assert (rows["build"]["retries"], rows["approve_merge"]["state"], rows["approve_merge"]["retries"]) == (1, "waiting", 0)


def test_実行中の工程は今までの秒を足し_落ちた記録では失敗にする() -> None:
    times = [_time("mode", 0, 1), _time("prepare", 1, 2), _time("build", 2, 12), _time("build", 20, None, ok=False)]
    rows = _rows("build", times)
    assert (rows["prepare"]["state"], rows["prepare"]["seconds"], rows["docs"]["state"]) == ("done", 60, "pending")
    assert rows["build"] == {
        "id": "build", "label": "AI がコードを書く", "state": "running", "started_at": "2026-12-14T00:02:00+00:00", "seconds": 1200, "retries": 1,
    }  # fmt: skip
    lost = _rows("build", times, "lost")["build"]
    assert (lost["state"], lost["seconds"]) == ("failed", 600)


def test_直す工程の実行中は_渡した工程が失敗で_戻って通る工程は未着手になる() -> None:
    times = [_time("check", 0, 1), _time("pr", 1, 2), _time("merge", 2, 3, ok=False), _time("fix", 3, None, ok=False)]
    output = {"text": "CI の出力", "truncated": False}
    rows = _rows("merge", times, outputs={"merge": output})
    assert (rows["merge"]["state"], rows["merge"]["output"], rows["fix"]["state"]) == ("failed", output, "running")
    times[-1] = _time("fix", 3, 4)
    again = _rows("check", [*times, _time("check", 4, None, ok=False)])
    assert [again[i]["state"] for i in ("check", "fix", "pr", "merge")] == ["running", "done", "pending", "failed"]


def test_モードを切り替えた_Issue_は切り替える前に通った工程の後に先の工程が並ぶ() -> None:
    switched = [{"from": "standard", "mode": "light", "after": "switch_build", "step": "check", "toward": "down"}]
    times = [_time("prepare", 0, 1), _time("build", 1, 2), _time("switch_build", 2, 3), _time("check", 3, None, ok=False)]
    ids = list(_rows("check", times, mode="light", mode_switches=switched))
    assert ids[:9] == ["mode", "review_criteria", "split", "prepare", "write_tests", "build", "split_built", "switch_build", "check"]
    assert "write_design" not in ids and ids[-1] == "close"


def test_このバージョンに無いモードの記録とモードを決める前の記録も読める() -> None:
    assert list(_rows("old", [_time("old", 0, None, ok=False)], mode="gone")) == ["mode", "old"]
    before = {**flow.first_record(7), "step": "mode", "times": [_time("mode", 0, None, ok=False)]}
    assert [(r["id"], r["state"]) for r in step_progress.step_rows(before, "running")] == [("mode", "running")]


def test_一覧の形と大きさは変わらず_工程の経過と出力は_1_件を指したときだけ出る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir()
    mine = {"pid": os.getpid(), "pid_start": process_start.recorded_start(os.getpid()), "host": socket.gethostname()}
    sizes = []
    for text in ("", "x" * KEPT_TAIL):  # 出力の大きさは一覧に効かない
        for number in (7, 8):
            job = flow.Job.open(number, folder, repo, Fake(repo))
            job.data.update(
                mode="prototype", status="running", step="check", times=[_time("check", 0, 1, ok=False)], **mine,
                outputs={"check": {"text": text, "truncated": False}},
            )  # fmt: skip
            flow.keep(job)
        monkeypatch.chdir(repo)
        for numbers in ((), ("7", "8")):
            items = _status(capsys, *numbers)
            assert [set(i) for i in items] == [
                {"kind", "name", "result", "mode", "step", "reason", "pr", "usd", "usd_estimated", "usd_metered", "tokens", "started_at", "updated_at", "slot"}
            ] * 2  # fmt: skip
            sizes.append(len(json.dumps(items)))
    assert len(set(sizes)) == 1
    (one,) = _status(capsys, "7")
    assert next(s for s in one["step_progress"] if s["id"] == "check")["output"]["text"] == "x" * KEPT_TAIL
