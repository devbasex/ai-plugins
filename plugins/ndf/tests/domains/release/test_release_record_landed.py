"""まとめたリリースの結果の確かめ（`release-steps records --landed`。#4304）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.domains.release import cli as release_cli
from ndf.domains.release import record, record_decide

from ._fakes import strategy
from .test_release_record import COMMITS, MERGE, RELEASE, VERSION, _closed_by_squash, _commit, _hub, _included_hub


# --- #4304: まとめたリリースの結果の確かめ（records --landed） -----------------------------------------------


def _landed_cli(tmp_path, monkeypatch, capsys, hub, number, *extra):
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(release_cli, "_strategy", lambda args: strategy("plugin"))
    code = release_cli.main(["records", "--root", str(tmp_path), "--pr", str(number), "--landed", *extra])
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])


@pytest.mark.parametrize("holders", [[], [11], [3, 11, 12]])
def test_4304_records_landed_returns_the_version_the_included_pulls_and_the_holders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], holders: list[int]
) -> None:
    code, out = _landed_cli(tmp_path, monkeypatch, capsys, _included_hub([12, 3, 11], holders), RELEASE)
    assert code == 0 and out["status"] == "ok"
    assert out["outputs"] == {"version": VERSION, "included": [3, 11, 12], "holders": holders}


def test_4304_records_landed_follows_each_units_own_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = _hub()
    lines = "\n".join(
        [
            record_decide.included_trailer([11, 12]),
            record_decide.unit_trailer("a", VERSION, [11]),
            record_decide.unit_trailer("b", "2.0.1", [12]),
        ]
    )
    hub.commits_of["r" * 40] = [_commit("r" * 40, f"Release: a v1.2.4\n\n{lines}\n", "d2" * 20), *COMMITS[1:]]
    record.write(hub, RELEASE, "main")
    _code, out = _landed_cli(tmp_path, monkeypatch, capsys, hub, RELEASE)
    assert out["outputs"] == {"version": VERSION, "included": [11, 12], "holders": [11, 12]}


def test_4304_records_landed_stops_on_a_pull_not_merged_to_production(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = _hub()
    hub.pulls[RELEASE] = hub.pulls[RELEASE]._replace(merged=False, state="open")
    code, out = _landed_cli(tmp_path, monkeypatch, capsys, hub, RELEASE)
    assert code != 0 and out["status"] == "stopped" and out["cause"]["detail"]


def test_4304_records_landed_reads_a_release_pull_closed_by_a_fast_forward_squash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    message = f"Land #{RELEASE}\n\nNDF-Landed-PR: {RELEASE}\nNDF-Approved-Head: {'r' * 40}\n"
    hub = _closed_by_squash(message)
    hub.responses[("GET", "/repos/o/r/commits")] = [_commit("f" * 40, "後のコミット"), _commit(MERGE, message)]
    record.write(hub, RELEASE, "main", production_sha=MERGE)
    code, out = _landed_cli(tmp_path, monkeypatch, capsys, hub, RELEASE)
    assert code == 0 and out["outputs"] == {"version": VERSION, "included": [11, 12], "holders": [11, 12]}


def test_4304_records_landed_does_not_take_the_selection_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _landed_cli(tmp_path, monkeypatch, capsys, _hub(), RELEASE, "--version", VERSION)
    assert code != 0 and out["status"] == "stopped"
