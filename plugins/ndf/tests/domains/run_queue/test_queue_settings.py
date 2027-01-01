"""`ndf supervisor` の値を設定から読む: 同時に流す数は所有PC、優先と範囲は clone の個人設定。
前のバージョンが状態の保存先に覚えた値は、初めて打ったときに設定へ移して消す（#6247）。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from gone_rows import write_settings
from ndf.contracts import causes, limits
from ndf.core import places, settings
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import concurrency, discover_run, history, plan, priority, scope
from ndf.domains.run import record
from ndf.domains.settings import write
from settings_records import assert_unrecorded, block_records, hide_user_name, records

NOW = {"kind": "milestone", "name": "03 今"}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    monkeypatch.setattr(queue_cli, "_serve", lambda *_args: 0)
    return main


def _host_set(key: str, value: Any) -> None:
    write.remember(os.environ, key, value)


def test_何も書かなければ前と同じ値で動く(repo: Path) -> None:
    assert concurrency.saved_limit(os.environ) is None
    assert priority.rank_of(str(repo), os.environ) is None
    assert scope.scope_of(str(repo), os.environ) is None
    _assert_fixed(repo)


def _assert_fixed(repo: Path) -> None:
    """公開の設定から外した値が、外す前の既定と同じか（#7758）。"""
    # conftest がこの間隔の秒だけを 0 にするので、効いている値は上限の設定から来たことを、本物の秒は表の行で確かめる
    assert (plan.judge_gap(), limits.value(plan.JUDGE_INTERVAL, "seconds")) == (limits.seconds(plan.JUDGE_INTERVAL), 300)
    assert history.keep_days() == 90
    timing = discover_run.timing_of(str(repo), os.environ)
    assert (timing.below, timing.interval, timing.min_seconds) == (3, 604800, 21600)
    assert concurrency.merge_limit(5) == 10


def test_外したキーは_所有PC_にもリポジトリにも書いても値が変わらない(repo: Path) -> None:
    queue = {"judge_interval_seconds": 60, "history_days": 7, "discover_min_seconds": 1, "merge_full": 1}
    for path in (Path(os.environ["XDG_CONFIG_HOME"]) / "ndf" / "settings" / "pc.json", repo / ".ndf" / "settings.json"):
        write_settings(path, {"queue": queue})
    _assert_fixed(repo)


def test_設定に書いた値を次の読みから使う(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _host_set("queue.concurrency", 3)
    assert queue_cli.main(["--priority", "2", "--scope", "milestone:03 今"]) == 0
    assert concurrency.saved_limit(os.environ) == 3
    assert (priority.rank_of(str(repo), os.environ), scope.scope_of(str(repo), os.environ)) == (2, NOW)
    local = json.loads((repo / ".ndf" / "settings.local.json").read_text(encoding="utf-8"))
    assert local["queue"] == {"priority": 2, "scope": "milestone:03 今"}
    assert "/.ndf/settings.local.json" in (repo / ".git" / "info" / "exclude").read_text(encoding="utf-8")
    capsys.readouterr()
    assert queue_cli.main(["--status"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["metrics"]
    assert got["concurrency"] == 3 and got["repos"] == []


def test_前のバージョンが覚えた値を初めて打ったときに設定へ移し_元のファイルを消す(repo: Path, tmp_path: Path) -> None:
    folder = places.prepare("ndf-queue", repo)
    gone = str(tmp_path / "gone")  # 無くなった clone の値は捨てる
    (folder / concurrency.OLD_FILE).write_text(json.dumps({"concurrency": 4}), encoding="utf-8")
    (folder / priority.OLD_FILE).write_text(json.dumps({str(repo): 3, gone: 1}), encoding="utf-8")
    (folder / scope.OLD_FILE).write_text(json.dumps({str(repo): NOW, gone: NOW}), encoding="utf-8")
    assert queue_cli.main(["--status"]) == 0
    assert concurrency.saved_limit(os.environ) == 4
    assert (priority.rank_of(str(repo), os.environ), scope.scope_of(str(repo), os.environ)) == (3, NOW)
    assert not any((folder / name).exists() for name in (concurrency.OLD_FILE, priority.OLD_FILE, scope.OLD_FILE))


def test_移す先に値があれば移す先を残す(repo: Path) -> None:
    folder = places.prepare("ndf-queue", repo)
    assert queue_cli.main(["--concurrency", "2", "--priority", "1"]) == 0
    (folder / concurrency.OLD_FILE).write_text(json.dumps({"concurrency": 4}), encoding="utf-8")
    (folder / priority.OLD_FILE).write_text(json.dumps({str(repo): 3}), encoding="utf-8")
    assert queue_cli.main(["--status"]) == 0
    assert (concurrency.saved_limit(os.environ), priority.rank_of(str(repo), os.environ)) == (2, 1)
    assert not (folder / concurrency.OLD_FILE).exists() and not (folder / priority.OLD_FILE).exists()


@pytest.mark.parametrize(("value", "retry"), [("label:urgent", f"set {scope.KEY} label:urgent"), ("all", f"unset {scope.KEY}")])
def test_AI_の中では_範囲の値が変わるなら_どの設定も変えずに断り_choice_で書く手順を示す(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], value: str, retry: str
) -> None:
    assert queue_cli.main(["--scope", "milestone:03 今"]) == 0  # 人の端末からは断らない
    monkeypatch.setenv("CLAUDECODE", "1")
    capsys.readouterr()
    assert queue_cli.main(["--priority", "2", "--scope", value]) != 0
    cause = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["cause"]
    assert cause["kind"] == "refused" and f"ndf settings {retry}" in cause["detail"] and "--choice <質問の ID>" in cause["detail"]
    assert (scope.scope_of(str(repo), os.environ), priority.rank_of(str(repo), os.environ)) == (NOW, None)
    assert queue_cli.main(["--priority", "2", "--scope", "milestone:03 今"]) == 0  # 今と同じ値
    assert priority.rank_of(str(repo), os.environ) == 2


@pytest.mark.parametrize("inside", ["0", "1"])
def test_concurrency_はコンテナの中でも外でも所有PC_に書く(repo: Path, monkeypatch: pytest.MonkeyPatch, inside: str) -> None:
    """コンテナのスコープは廃止した（#6435）。コンテナを作り直しても消えない所有PC に書き、コンテナのファイルを作らない。"""
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    monkeypatch.setenv(settings.CONTAINER_ENV, inside)
    assert queue_cli.main(["--concurrency", "4"]) == 0
    got = settings.Settings(None, None, os.environ).resolve(concurrency.KEY)
    assert (got.value, got.scope) == (4, settings.PC)
    assert not settings.retired_path(os.environ).exists()


def test_コンテナのスコープに残った上限を所有PC_へ移して消す(repo: Path) -> None:
    left = settings.retired_path(os.environ)
    left.parent.mkdir(parents=True, exist_ok=True)
    left.write_text(json.dumps({"version": 1, "queue": {"concurrency": 7}}), encoding="utf-8")
    assert queue_cli.main(["--status"]) == 0
    assert concurrency.saved_limit(os.environ) == 7
    assert settings.Settings(None, None, os.environ).resolve(concurrency.KEY).scope == settings.PC
    assert json.loads(left.read_text(encoding="utf-8")) == {"version": 1}
    assert _recorded() == [
        ("set", "pc", concurrency.KEY, None, 7, write.ADOPTED_BY),
        ("unset", "container", concurrency.KEY, 7, None, write.ADOPTED_BY),
    ]


def test_置けないスコープの値は使わない(repo: Path) -> None:
    # 同時に流す数は所有PC だけに置ける。リポジトリに書いても使わない
    (repo / ".ndf").mkdir(exist_ok=True)
    (repo / ".ndf" / "settings.json").write_text(json.dumps({"version": 1, "queue": {"concurrency": 9}}), encoding="utf-8")
    assert concurrency.saved_limit(os.environ) is None
    got = settings.Settings(repo, repo, os.environ).resolve(concurrency.KEY)
    assert [u.reason for u in got.unused if u.written.scope == settings.REPO] == [settings.NOT_ALLOWED]


def _recorded() -> list[tuple[Any, ...]]:
    return [(r["action"], r["scope"], r["key"], r.get("before"), r.get("after"), r["by"]) for r in records()]


def test_引数で書いた値を_打った人の名前で記録する(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOGNAME", "bob")
    assert queue_cli.main(["--concurrency", "3", "--priority", "2", "--scope", "milestone:03 今"]) == 0
    assert sorted(_recorded(), key=lambda row: row[2]) == [
        ("set", "pc", concurrency.KEY, None, 3, "bob"),
        ("set", "local", priority.KEY, None, 2, "bob"),
        ("set", "local", scope.KEY, None, "milestone:03 今", "bob"),
    ]


def test_前のバージョンの値を移したら_NDF_が移したと記録する(repo: Path) -> None:
    folder = places.prepare("ndf-queue", repo)
    (folder / concurrency.OLD_FILE).write_text(json.dumps({"concurrency": 4}), encoding="utf-8")
    (folder / priority.OLD_FILE).write_text(json.dumps({str(repo): 3}), encoding="utf-8")
    (folder / scope.OLD_FILE).write_text(json.dumps({str(repo): NOW}), encoding="utf-8")
    assert queue_cli.main(["--status"]) == 0
    assert sorted(_recorded(), key=lambda row: row[2]) == [
        ("set", "pc", concurrency.KEY, None, 4, write.ADOPTED_BY),
        ("set", "local", priority.KEY, None, 3, write.ADOPTED_BY),
        ("set", "local", scope.KEY, None, "milestone:03 今", write.ADOPTED_BY),
    ]


def test_利用者の名前を引けなくても_上限を書いて_UID_を書いた人として記録する(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    who = hide_user_name(monkeypatch)
    assert queue_cli.main(["--concurrency", "3"]) == 0
    assert concurrency.saved_limit(os.environ) == 3
    assert [(r["key"], r["after"], r["by"]) for r in records()] == [(concurrency.KEY, 3, who)]


def test_上限を書いた後に記録だけが失敗したら_書き終えたことと記録が無いことを返す(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    block_records()
    assert queue_cli.main(["--concurrency", "3"]) == causes.exit_code("incomplete")
    assert_unrecorded(json.loads(capsys.readouterr().out.splitlines()[-1]), settings.scope_dir(os.environ) / "pc.json")
    assert concurrency.saved_limit(os.environ) == 3 and records() == []
