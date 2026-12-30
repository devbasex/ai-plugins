"""`ndf settings move-sub-repository`: 個人設定 `queue.sub_repository` を、メインの共有の設定 `queue.sub_patrols` へ移す（#7305）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from settings_records import assert_unrecorded, block_records, records

from ndf.contracts import result
from ndf.domains.queue import sub_patrols
from ndf.domains.settings import cli, write

TOOL = "example/Tool"
KEPT = {sub_patrols.STOCKTAKE: {}, sub_patrols.DOCS: {}}


class Pair:
    """メインリポジトリとサブリポジトリの clone。"""

    def __init__(self, base: Path) -> None:
        self.main, self.sub = base / "main", base / "sub"
        for root, name in ((self.main, "example/main"), (self.sub, TOOL)):
            (root / ".ndf").mkdir(parents=True)
            git_sandbox.sh(root, "init", "-q")
            git_sandbox.sh(root, "remote", "add", "origin", f"https://github.com/{name}.git")
        self.shared, self.local = self.main / ".ndf/settings.json", self.sub / ".ndf/settings.local.json"
        self.put(self.shared, {})
        self.put(self.local, {"queue": {"sub_repository": True, "scope": "label:needs"}})

    def put(self, path: Path, data: dict[str, Any]) -> None:
        path.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")

    def files(self) -> tuple[bytes, bytes]:
        return self.shared.read_bytes(), self.local.read_bytes()


@pytest.fixture
def pair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Pair:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return Pair(tmp_path)


def _move(pair: Pair, capsys: pytest.CaptureFixture[str], *by: str) -> dict[str, Any]:
    code = cli.main(["move-sub-repository", "--main", str(pair.main), "--root", str(pair.sub), *by])
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result.errors(got, code) == []
    return got


def _queue(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")).get("queue", {})


def test_移すと_メインに棚卸しと文書の巡回だけが書かれ_個人設定から消える(pair: Pair, capsys):
    others = {"example/lib": "same_as_main"}
    pair.put(pair.shared, {"queue": {"discover_below": 3, "sub_patrols": others}})
    assert _move(pair, capsys)["status"] == "ok"
    assert _queue(pair.shared) == {"discover_below": 3, "sub_patrols": {**others, TOOL: KEPT}}
    assert _queue(pair.local) == {"scope": "label:needs"}
    git_sandbox.sh(pair.sub, "commit", "-q", "--allow-empty", "-m", "最初", identity=True)
    git_sandbox.sh(pair.sub, "update-ref", "refs/remotes/origin/main", "HEAD")
    git_sandbox.sh(pair.sub, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    found = {kind: sub_patrols.patrol_for([pair.main], TOOL, pair.sub, kind, {}) for kind in sub_patrols.KINDS}
    assert [kind for kind, patrol in found.items() if patrol is not None and patrol.runs] == [sub_patrols.STOCKTAKE, sub_patrols.DOCS]

    before = pair.files()
    assert _move(pair, capsys)["status"] == "ok" and pair.files() == before  # もう一度実行しても変わらない


def test_移すと_メインへの書き込みと個人設定の削除を_渡した人の名前で1行ずつ記録する(pair: Pair, capsys):
    assert _move(pair, capsys, "--by", "alice")["status"] == "ok"
    added, removed = records()
    assert (added["action"], added["key"], added["scope"], added["after"]) == ("set", sub_patrols.KEY, "repo", {TOOL: KEPT})
    assert (removed["action"], removed["key"], removed["scope"], removed["before"]) == ("unset", "queue.sub_repository", "local", True)
    assert (added["by"], removed["by"]) == ("alice", "alice")


def test_メインにもうある設定は_値を変えずに個人設定だけを消す(pair: Pair, capsys):
    pair.put(pair.shared, {"queue": {"sub_patrols": {TOOL.lower(): {"discover": {}}}}})
    before = pair.shared.read_bytes()
    assert _move(pair, capsys)["status"] == "ok"
    assert pair.shared.read_bytes() == before and "sub_repository" not in _queue(pair.local)


def test_メインへ書けなければ_個人設定も変えない(pair: Pair, capsys, monkeypatch: pytest.MonkeyPatch):
    def full(path: Path, _text: str) -> None:
        raise OSError(f"書けない: {path}")

    monkeypatch.setattr(write, "replace_file", full)
    before = pair.files()
    assert _move(pair, capsys)["status"] == "stopped" and pair.files() == before


def test_個人設定を消せなければ理由を返し_もう一度実行すると続きから移る(pair: Pair, capsys, monkeypatch: pytest.MonkeyPatch):
    real = write.replace_file

    def only_main(path: Path, text: str) -> None:
        if path == pair.local:
            raise OSError("書けない")
        real(path, text)

    with monkeypatch.context() as patched:
        patched.setattr(write, "replace_file", only_main)
        assert _move(pair, capsys)["status"] == "stopped"
    assert _queue(pair.shared)["sub_patrols"] == {TOOL: KEPT} and _queue(pair.local)["sub_repository"] is True
    assert _move(pair, capsys)["status"] == "ok" and "sub_repository" not in _queue(pair.local)


def test_worktreeを渡しても_計画が読むメインディレクトリへ書く(pair: Pair, capsys, tmp_path: Path):
    git_sandbox.sh(pair.main, "add", "-A")
    git_sandbox.sh(pair.main, "commit", "-q", "-m", "最初", identity=True)
    git_sandbox.sh(pair.main, "worktree", "add", "-q", "-b", "work", str(tmp_path / "work"))
    code = cli.main(["move-sub-repository", "--main", str(tmp_path / "work"), "--root", str(pair.sub)])
    assert code == 0 and _queue(pair.shared)["sub_patrols"] == {TOOL: KEPT}
    assert _queue(tmp_path / "work/.ndf/settings.json") == {}


@pytest.mark.parametrize("queue", [{}, {"sub_repository": False}])
def test_前のキーが真でなければ_何も書かない(pair: Pair, capsys, queue: dict[str, Any]):
    pair.put(pair.local, {"queue": queue})
    before = pair.files()
    assert _move(pair, capsys)["status"] == "ok" and pair.files() == before


def test_前のキーが残っていても_ほかの設定を読み書きでき_残った値は変わらない(pair: Pair, capsys):
    def settings(*args: str) -> dict[str, Any]:
        assert cli.main([*args, "--root", str(pair.sub)]) == 0
        return json.loads(capsys.readouterr().out.splitlines()[-1])

    settings("set", "queue.scope", "label:other", "--scope", "local")
    settings("set", "queue.discover_below", "5", "--scope", "repo")
    assert settings("get", "queue.scope")["items"][0]["value"] == "label:other"
    assert "queue.sub_repository" not in {item["key"] for item in settings("list")["items"]}
    assert _queue(pair.local) == {"sub_repository": True, "scope": "label:other"}
    settings("unset", "queue.scope", "--scope", "local")
    assert _queue(pair.local) == {"sub_repository": True}


def test_メインと同じリポジトリは断る(pair: Pair, capsys):
    pair.sub = pair.main
    before = pair.shared.read_bytes()
    assert _move(pair, capsys)["status"] == "stopped" and pair.shared.read_bytes() == before


def test_メインへ書いた後に記録だけが失敗しても_もう一度実行すれば続きから移る(pair: Pair, capsys):
    block_records()
    assert_unrecorded(_move(pair, capsys), pair.shared)
    assert_unrecorded(_move(pair, capsys), pair.local)
    assert _queue(pair.shared) == {"sub_patrols": {TOOL: KEPT}} and _queue(pair.local) == {"scope": "label:needs"}
    assert _move(pair, capsys)["status"] == "ok"
