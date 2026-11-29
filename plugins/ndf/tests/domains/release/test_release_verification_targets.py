"""リリース後テストの行に確認対象のハッシュ値を書き、ハッシュ値が今と同じ行だけを数える（#4735 の Task 16。`verification-record --records`・`to_test`）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.adapters.github import Authored
from ndf.domains.release import acceptance_record_decide as ard
from ndf.domains.release import cli as release_cli
from ndf.domains.release import record, record_decide

from ._fakes import FakeHub
from .test_release_verification_unversioned import RECORD_PULL, WEB, _check, _hub, _made, _written

NOW, OLD = "111111111111", "000000000000"


def _row(issue: int, outcome: str, target: str | None = None) -> dict:
    return {"number": issue, "result": outcome, "evidence": "e"} | ({"target": target} if target else {})


def test_current_checks_keeps_only_rows_of_the_current_target() -> None:
    checks = [{"version": "v", "issues": [_row(7, "failed", OLD), _row(7, "passed", NOW), _row(7, "failed"), _row(8, "passed", NOW)]}]
    got = record_decide.current_checks(checks, {7: NOW})
    # ハッシュ値の違う行・持たない行・対象に無い Issue の行は数えない。記録の順と他の欄は保つ
    assert got == [{"version": "v", "issues": [_row(7, "passed", NOW)]}]
    assert record_decide.current_checks(checks, None) == checks


def test_to_test_counts_only_rows_of_the_current_target() -> None:
    checks = [{"version": "v", "issues": [_row(7, "passed", OLD), _row(8, "passed", NOW)]}]
    # 7 は前のハッシュ値の合格しか無いのでテストし直す。対応の記録の無い値（targets が無い）は今のまま
    assert record_decide.to_test([None], [7, 8], checks, {7: NOW, 8: NOW}) == [{"environment": None, "issue": 7}]
    assert record_decide.to_test([None], [7, 8], checks) == []


def _with_map(hub: FakeHub, version: str) -> None:
    m = ard.AcceptanceMap("c" * 40, None, None, (), {7: NOW}, version, None)
    hub.comments_of.setdefault(RECORD_PULL, []).append(Authored("octocat", "OWNER", ard.render_acceptance(m, RECORD_PULL)))


def test_write_verification_writes_the_target_of_each_row() -> None:
    hub = _hub(_made((WEB,)))
    record.write_verification(hub, RECORD_PULL, _check((WEB,)), unversioned=True, targets={7: NOW})
    assert [r["target"] for r in _written(hub)[0]["issues"]] == [NOW]
    # 対応の記録の対象に無い Issue の行は書かない
    with pytest.raises(record.RecordError, match="#8"):
        record.write_verification(hub, RECORD_PULL, _check((WEB,), issue=8), unversioned=True, targets={7: NOW})
    assert len(_written(hub)) == 1


def test_write_verification_needs_the_records_output_where_an_acceptance_map_exists() -> None:
    hub = _hub(_made((WEB,)))
    _with_map(hub, _check((WEB,))["version"])
    with pytest.raises(record.RecordsRequired):
        record.write_verification(hub, RECORD_PULL, _check((WEB,)), unversioned=True)
    assert _written(hub) == []


def test_retest_reason_is_asked_only_for_a_failure_of_the_current_target() -> None:
    old_failure = _check((WEB,), "failed") | {"issues": [_row(7, "failed", OLD)]}
    hub = _hub(_made((WEB,)), checks=(old_failure,))
    # 訂正で無効になった不合格には retest_reason を求めない
    record.write_verification(hub, RECORD_PULL, _check((WEB,), "failed"), unversioned=True, targets={7: NOW})
    with pytest.raises(record.RetestWithoutReason):
        record.write_verification(hub, RECORD_PULL, _check((WEB,)), unversioned=True, targets={7: NOW})


def _cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys, hub: FakeHub, *more: str) -> dict:
    path = tmp_path / "verification.json"
    path.write_text(json.dumps({"version": "1.2.4", "issues": [_row(7, "passed")]}), encoding="utf-8")
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    release_cli.main(["verification-record", "--root", str(tmp_path), "--pr", str(RECORD_PULL), "--record", str(path), *more])
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_cli_passes_the_targets_of_the_saved_records_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    hub = FakeHub()
    hub.comments_of[RECORD_PULL] = [Authored("octocat", "OWNER", record_decide.render_record(record_decide.Record("1.2.4", 20, (11,))))]
    _with_map(hub, "1.2.4")
    got = _cli(tmp_path, monkeypatch, capsys, hub)
    assert got["cause"]["kind"] == "precondition" and "--records" in got["summary"]
    saved = tmp_path / "records.json"
    saved.write_text(json.dumps({"outputs": {"acceptance_targets": [{"issue": 7, "target": NOW, "changed": False}]}}), encoding="utf-8")
    assert _cli(tmp_path, monkeypatch, capsys, hub, "--records", str(saved))["status"] == "ok"
    assert record.read(hub, RECORD_PULL).verifications[-1]["issues"][0]["target"] == NOW
    # acceptance_targets の無い出力（対応の記録の無い値）は渡さない
    saved.write_text(json.dumps({"outputs": {"release": None}}), encoding="utf-8")
    assert _cli(tmp_path, monkeypatch, capsys, hub, "--records", str(saved))["cause"]["kind"] == "precondition"
