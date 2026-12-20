"""`ndf supervisor` の周の始めのメインディレクトリの早送り（#6619）: ベースブランチにいて早送りできるときだけ早送りし、マージの後の設定を
読む。未コミットの変更が塞ぐとき・別のブランチにいるときは、メインディレクトリを変えず、周を止めない。git は本物を使う。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import strategy_fixture
from ndf.domains.queue import world as world_mod

# コミットの書き手（テストの機械の git の設定に依らない）
IDENT = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
SETTINGS = Path(".ndf") / "settings.json"
SESSION = {"about": "試し用のセッション", "reach": "ndf verify session", "parallel": 1}


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *IDENT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _write_settings(root: Path, environments: dict) -> None:
    (root / SETTINGS).write_text(json.dumps({"version": 1, "verify": {"environments": environments}}), encoding="utf-8")


@pytest.fixture
def repos(tmp_path: Path) -> tuple[Path, Path]:
    """メインディレクトリ（ベースブランチ develop）と、環境の設定を足すコミットを develop へ push した別の clone。"""
    origin, main, writer = tmp_path / "origin.git", tmp_path / "main", tmp_path / "writer"
    _git(tmp_path, "init", "-q", "--bare", "-b", "develop", str(origin))
    _git(tmp_path, "init", "-q", "-b", "develop", str(main))
    strategy_fixture.write(main, "web-develop")
    _write_settings(main, {})
    (main / ".gitignore").write_text(".ndf/var/\n", encoding="utf-8")
    _git(main, "add", "-A")
    _git(main, "commit", "-q", "-m", "init")
    _git(main, "remote", "add", "origin", str(origin))
    _git(main, "push", "-q", "-u", "origin", "develop")
    _git(tmp_path, "clone", "-q", "-b", "develop", str(origin), str(writer))
    _write_settings(writer, {"trial-session": SESSION})
    _git(writer, "commit", "-q", "-am", "環境を足す")
    _git(writer, "push", "-q", "origin", "develop")
    return main, writer


def test_ベースブランチにいて早送りできれば_supervisor_の周はマージの後の環境の設定を読む(repos: tuple[Path, Path]) -> None:
    main, writer = repos
    world = world_mod.World(1)
    assert world.verify_settings(str(main))[1] == {}
    world.sync_main(str(main))
    assert _git(main, "rev-parse", "HEAD") == _git(writer, "rev-parse", "HEAD")
    assert world.verify_settings(str(main))[1] == {"trial-session": SESSION}


def test_未コミットの変更が早送りを塞げば_メインディレクトリを変えず周を止めない(
    repos: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    main, _writer = repos
    before = _git(main, "rev-parse", "HEAD")
    _write_settings(main, {"local": SESSION})  # 手元で書きかけの設定
    world = world_mod.World(1)
    world.sync_main(str(main))  # 例外を出さない
    assert _git(main, "rev-parse", "HEAD") == before
    assert json.loads((main / SETTINGS).read_text(encoding="utf-8"))["verify"]["environments"] == {"local": SESSION}
    assert "未コミットの変更" in capsys.readouterr().err
    world.sync_main(str(main))
    assert capsys.readouterr().err == ""  # 同じ理由は周ごとに繰り返さない


def test_別のブランチにいれば_メインディレクトリを変えず周を止めない(repos: tuple[Path, Path]) -> None:
    main, _writer = repos
    _git(main, "checkout", "-q", "-b", "topic")
    before = _git(main, "rev-parse", "HEAD")
    world_mod.World(1).sync_main(str(main))
    assert _git(main, "rev-parse", "--abbrev-ref", "HEAD") == "topic" and _git(main, "rev-parse", "HEAD") == before


def test_ブランチ戦略の設定を読めなくても周を止めない(repos: tuple[Path, Path]) -> None:
    main, _writer = repos
    (main / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    before = _git(main, "rev-parse", "HEAD")
    world_mod.World(1).sync_main(str(main))
    assert _git(main, "rev-parse", "HEAD") == before
