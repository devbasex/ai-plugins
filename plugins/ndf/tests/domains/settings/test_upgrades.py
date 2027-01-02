"""`ndf settings upgrades`: 新しいバージョンへの対応の項目を示し、済んだ対応を `.ndf/upgrades.json` に記録する（#6855）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from ndf import contracts
from ndf.contracts import result
from ndf.core import upgrades as core
from ndf.domains.settings import cli, upgrades

RECORD = ".ndf/upgrades.json"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """記録が無く、無くしたキー（release.json の changelog）とフェーズを持つリポジトリ。lock のファイルは無い。"""
    root = tmp_path / "repo"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    _put(root, "release.json", {"version": 1, "changelog": "CHANGELOG.md", "undistributed": ["docs/"]})
    _put(root, "project.json", {"version": 1, "phase": "early"})
    return root


def _put(root: Path, name: str, data: dict[str, Any]) -> None:
    (root / ".ndf").mkdir(exist_ok=True)
    (root / ".ndf" / name).write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root / ".ndf")): p.read_bytes() for p in (root / ".ndf").rglob("*") if p.is_file()}


def _run(root: Path, digest: Any = None, done: Any = None, decline: Any = None, reason: Any = None) -> dict[str, Any]:
    got = upgrades.run(root, digest, done, decline, reason)
    assert result.errors(got) == []
    return got


def _states(got: dict[str, Any]) -> dict[str, str]:
    return {i["id"]: i["state"] for i in got["items"] if i["kind"] == "upgrade"}


def _rows(root: Path) -> dict[str, Any]:
    data = json.loads((root / RECORD).read_text(encoding="utf-8"))
    assert contracts.schema_errors(data, contracts.schema_path("settings-upgrades")) == []
    return data["items"]


def test_記録の無いリポジトリで初めの組が一度に当たり_2_回目は何も変えない(repo: Path) -> None:
    before = _files(repo)
    shown = _run(repo)
    assert shown["status"] == "gate" and _files(repo) == before  # 示すだけでは書かない
    assert [i["path"] for i in shown["items"] if i["kind"] == "settings-file"] == [".ndf/release.json"]

    got = _run(repo, shown["metrics"]["digest"])
    assert got["status"] == "ok" and got["metrics"]["open"] == shown["metrics"]["open"] - 3  # 旧いキーを見る 3 つの項目も一度に済む
    assert json.loads(_files(repo)["release.json"]) == {"version": 1, "undistributed": ["docs/"]}
    assert _files(repo)["project.json"] == before["project.json"]
    assert {k: r["state"] for k, r in _rows(repo).items()} == {
        "old-keys": "done", "gone-keys": "done", "material-libraries": "done", "phase": "done", "glossary": "not_applicable", "regenerate": "not_applicable",
        "verify-environments": "not_applicable", "worktree-deps": "not_applicable",
    }  # fmt: skip

    after = _files(repo)
    assert _run(repo)["status"] == "ok"
    assert _run(repo, shown["metrics"]["digest"])["status"] == "ok"
    assert _files(repo) == after


def test_コマンドのエントリポイントが返すどの判定の項目も結果のスキーマに合う(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """結果がスキーマに合うかは、`tests/conftest.py` の `_checked_emit` が出力のたびに確かめ、合わなければ落とす。"""

    def shown(*argv: str) -> dict[str, Any]:
        cli.main(["upgrades", "--root", str(repo), *argv])
        return json.loads(capsys.readouterr().out.splitlines()[-1])

    first = shown()
    assert first["status"] == "gate"
    assert shown("--apply", first["metrics"]["digest"])["status"] == "ok"
    last = shown("--decline", "mvv", "--reason", "方針を別の文書に置いている")
    seen = {*_states(first).values(), *_states(last).values()}
    assert seen == {core.OPEN, core.ELSEWHERE, *core.SETTLED}


def test_示した後に設定が変わっていれば何も書かない(repo: Path) -> None:
    digest = _run(repo)["metrics"]["digest"]
    _put(repo, "release.json", {"version": 1, "changelog": "docs/CHANGELOG.md"})
    before = _files(repo)
    assert _run(repo, digest)["cause"]["kind"] == "refused"
    assert _files(repo) == before


def test_途中で止まっても済んだ項目を飛ばして続きから進む(repo: Path) -> None:
    _run(repo, _run(repo)["metrics"]["digest"])
    assert _run(repo, done="boundary-paths")["cause"]["kind"] == "refused"  # まだ書いていないものを済みと記録しない
    _put(repo, "pace.json", {"version": 1, "boundary_paths": ["billing/**"]})
    _run(repo, done="boundary-paths")
    states = _states(_run(repo))
    assert states["boundary-paths"] == "done"
    assert {k for k, s in states.items() if s == "open"} == {"branch-strategy", "mvv", "project-tests", "queue-assignee", "sub-patrols"}


def test_行わないと決めた項目は理由とともに残り_また出ない(repo: Path) -> None:
    assert _run(repo, decline="mvv", reason=" ")["cause"]["kind"] == "invalid"
    assert not (repo / RECORD).exists()
    _run(repo, decline="mvv", reason="試作なので決めない")
    assert _rows(repo)["mvv"]["reason"] == "試作なので決めない"
    row = next(i for i in _run(repo)["items"] if i.get("id") == "mvv")
    assert (row["state"], row["reason"]) == ("declined", "試作なので決めない") and "steps" not in row


def test_開いている_Issue_へ担当者を付ける案内が出て_絞らない方法も載り_記録すると消える(repo: Path) -> None:
    _run(repo, _run(repo)["metrics"]["digest"])  # 旧いキーが残っていなくても、記録するまでは済みにならない
    row = next(i for i in _run(repo)["items"] if i.get("id") == "queue-assignee")
    assert (row["state"], row["approval"]) == ("open", False) and "担当者を付ける" in row["gain"]
    assert "ndf supervisor --take-ready" in row["steps"] and "ndf settings set queue.assignee all --scope local" in row["steps"]
    _run(repo, done="queue-assignee")
    assert _states(_run(repo))["queue-assignee"] == "done" == _rows(repo)["queue-assignee"]["state"]


def test_サブリポジトリの巡回の設定へ移すコマンドが案内され_記録すると消える(repo: Path) -> None:
    row = next(i for i in _run(repo)["items"] if i.get("id") == "sub-patrols")
    assert row["state"] == "open" and "ndf settings move-sub-repository --main" in row["steps"]
    _run(repo, done="sub-patrols")
    assert _states(_run(repo))["sub-patrols"] == "done"


def test_依存の置き換え候補の設定が残っていれば_旧いキーを済みと記録していても案内が出て_移行すると済む(repo: Path) -> None:
    _run(repo, _run(repo)["metrics"]["digest"])
    _put(repo, "upgrades.json", {"version": 2, "items": {"old-keys": {"state": "done", "ndf_version": "13.0.8"}}, "decisions": {}})
    seeds = {"libraries": [{"name": "pytest", "alternatives": ["ward"]}], "environment": [{"name": "法令"}]}
    _put(repo, "project.json", {"version": 1, "phase": "early", "materials": {"seeds": seeds}})
    shown = _run(repo)
    row = next(i for i in shown["items"] if i.get("id") == "material-libraries")
    assert row["state"] == "open" and "ndf settings migrate" in row["steps"]
    got = _run(repo, shown["metrics"]["digest"])
    assert _states(got)["material-libraries"] == "done"
    assert json.loads(_files(repo)["project.json"])["materials"] == {"seeds": {"environment": [{"name": "法令"}]}}


def test_利用者が既定から変えた値を黙って変えない(repo: Path) -> None:
    mine = {"version": 1, "phase": "production", "workflow": {"assembled_docs": "release", "split_docs": {"enabled": False}}}
    _put(repo, "project.json", mine)
    _put(repo, "settings.json", {"version": 1, "run": {"split_files": 9}})
    before = _files(repo)
    shown = _run(repo)
    assert [i["path"] for i in shown["items"] if i["kind"] == "settings-file"] == [".ndf/release.json"]  # 旧いキーの差分だけを見せる
    _run(repo, shown["metrics"]["digest"])
    after = _files(repo)
    assert {k: after[k] for k in ("project.json", "settings.json")} == {k: before[k] for k in ("project.json", "settings.json")}


def test_新しいバージョンが書いた知らない項目の記録を残す(repo: Path) -> None:
    future = {"state": "done", "ndf_version": "99.0.0"}
    _put(repo, "upgrades.json", {"version": 1, "items": {"from-the-future": future}})
    _run(repo, decline="mvv", reason="使わない")
    assert _rows(repo)["from-the-future"] == future and "from-the-future" not in _states(_run(repo))


@pytest.mark.parametrize(("kind", "args"), [("invalid", {"done": "no-such"}), ("invalid", {"decline": "no-such", "reason": "x"})])
def test_知らない項目は記録しない(repo: Path, kind: str, args: dict[str, str]) -> None:
    assert _run(repo, **args)["cause"]["kind"] == kind
    assert not (repo / RECORD).exists()


def test_リポジトリの外と壊れた記録では止まる(repo: Path, tmp_path: Path) -> None:
    assert _run(tmp_path)["cause"]["kind"] == "invalid"
    _put(repo, "upgrades.json", {"version": 2, "items": {}})
    assert _run(repo)["cause"]["kind"] == "invalid"


@pytest.mark.parametrize("name", ["upgrades.json", "pace.json", "mvv.json"])
@pytest.mark.parametrize(
    "args",
    [{}, {"digest": "0" * 64}, {"done": "queue-assignee"}, {"decline": "mvv", "reason": "使わない"}],
    ids=["示す", "apply", "done", "decline"],
)
def test_JSON_として読めない記録か設定では_ファイルの名前と位置を示し_何も書かずに止まる(
    repo: Path, name: str, args: dict[str, str]
) -> None:
    (repo / ".ndf" / name).write_text('{\n<<<<<<< HEAD\n  "version": 1\n=======\n', encoding="utf-8")
    before = _files(repo)
    got = _run(repo, **args)
    assert got["cause"]["kind"] == "invalid"
    assert f".ndf/{name}" in got["summary"] and "line 2 column 1" in got["summary"]
    assert _files(repo) == before


def test_この仕組みより前の機能と設定は初めの組にまとまっている() -> None:
    initial = [i for i in core.all_items() if i.initial]
    assert {i.since for i in initial} == {"12.4.49"}
    covered = {k for i in initial for k in i.keys}
    # 使い始めるときに決める設定は、どれも「対応は不要」でなく初めの組の項目が受け持つ
    wanted = {
        "project.phase", "project.test", "project.branch_strategy", "project.ci", "mvv.versions", "pace.boundary_paths",
        "glossary.source", "worktree.deps.run", "project.workflow.regenerate", "project.workflow.split_docs", "verify.environments",
    }  # fmt: skip
    assert wanted <= covered
