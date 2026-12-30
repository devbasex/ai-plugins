"""`ndf run` の空きを作る手順の、古いバージョンのキャッシュと venv・閉じ忘れた tmux のサーバーの片付け（#5890）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from ndf.core import places
from ndf.domains.relay.tmux import Done
from ndf.domains.run import detach, stale


def _versions(base: Path, *names: str) -> None:
    for name in names:
        (base / name / "bin").mkdir(parents=True)


def test_動いているプロセスが使うバージョンと今のバージョンと1つ前は残し_ほかの古いバージョンだけを消す(tmp_path: Path) -> None:
    cache, venv = tmp_path / "plugins/cache/ai-plugins/ndf", tmp_path / "cache/ndf/venv"
    for base in (cache, venv):
        _versions(base, "11.0.49", "12.0.0", "12.1.0", "12.2.2", "12.2.3", "12.3.0")
    (venv / "0123456789012345").mkdir()  # hook の lock の hash の venv は触らない
    texts = [
        f"bash {cache}/12.0.0/bin/ndf run 5890",  # 動いている ndf run が使うバージョンのキャッシュ
        f"{venv}/12.1.0/bin/python",  # 動いている ndf run が使うバージョンの venv
    ]
    assert stale.remove_old_versions([cache, venv], "12.2.3", texts) == []
    assert sorted(p.name for p in cache.iterdir()) == ["12.0.0", "12.2.2", "12.2.3", "12.3.0"]
    assert sorted(p.name for p in venv.iterdir()) == ["0123456789012345", "12.1.0", "12.2.2", "12.2.3", "12.3.0"]


def test_使っているバージョンは環境変数の指す先でも残す(tmp_path: Path) -> None:
    _versions(tmp_path, "12.0.0", "12.1.0", "12.2.0")
    assert stale.old_versions(tmp_path, "12.2.0", [str(tmp_path / "12.0.0")]) == []
    assert stale.old_versions(tmp_path, "12.2.0", [str(tmp_path / "12.0.00")]) == [tmp_path / "12.0.0"]


def test_作業場所の_venv_は_1_つ前の導入済みのバージョンの代わりに数えず_古くなれば消す(tmp_path: Path) -> None:
    _versions(tmp_path, "12.0.0", "12.0.0+src.0a", "12.1.0", "12.1.0+src.0b", "12.2.0", "12.2.0+src.0c")
    assert stale.old_versions(tmp_path, "12.2.0", []) == [tmp_path / "12.0.0", tmp_path / "12.0.0+src.0a"]


def test_Issue_を流していない_ndf_run_の_tmux_のサーバーだけを閉じる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, folder = tmp_path / "ai-plugins", tmp_path / "run"
    sockets = tmp_path / "tmux" / f"tmux-{os.getuid()}"
    sockets.mkdir(parents=True)
    for name in ("ndf-run-ai-plugins-1", "ndf-run-ai-plugins-2", "ndf-run-ai-plugins-3", "ndf-run-other-1", "default"):
        (sockets / name).touch()
    (folder / detach.FOLDER).mkdir(parents=True)
    (folder / detach.FOLDER / "ndf-run-ai-plugins-1.json").write_text(json.dumps({"issues": [5890]}))
    (folder / detach.FOLDER / "ndf-run-ai-plugins-2.json").write_text(json.dumps({"issues": []}))
    killed: list[str] = []

    class Fake:
        def __init__(self, name: str) -> None:
            self.name = name

        def has(self, name: str) -> bool:
            return True

        def kill(self, name: str) -> Done:
            killed.append(name)
            return Done(True, "")

    monkeypatch.setattr(detach, "server", lambda environ, name: Fake(name))
    assert stale.close_idle_servers(main, folder, {"TMUX_TMPDIR": str(tmp_path / "tmux")}) == []
    assert killed == ["ndf-run-ai-plugins-2", "ndf-run-ai-plugins-3"]


def test_queue_のサーバーとほかのリポジトリのサーバーは閉じない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`ndf supervisor --detach` のサーバーは queue の記録の保存先にマーカーがあり、`ndf run` の記録に Issue が無くても閉じない。
    リポジトリ `ai` の前置き `ndf-run-ai-` は、リポジトリ `ai-plugins` のサーバーに当たらない（#6236）。"""
    sockets = tmp_path / "tmux" / f"tmux-{os.getuid()}"
    sockets.mkdir(parents=True)
    for name in ("ndf-run-ai-plugins-1", "ndf-run-ai-plugins-2", "ndf-run-ai-1"):
        (sockets / name).touch()
    queue = places.resolve("ndf-queue", tmp_path) / detach.FOLDER
    queue.mkdir(parents=True)
    (queue / "ndf-run-ai-plugins-1.json").write_text(json.dumps({"issues": []}))
    killed: list[str] = []

    class Fake:
        def has(self, name: str) -> bool:
            return True

        def kill(self, name: str) -> Done:
            killed.append(name)
            return Done(True, "")

    monkeypatch.setattr(detach, "server", lambda environ, name: Fake())
    environ = {"TMUX_TMPDIR": str(tmp_path / "tmux")}
    assert stale.close_idle_servers(tmp_path / "ai-plugins", tmp_path / "run", environ) == []
    assert killed == ["ndf-run-ai-plugins-2"]
    killed.clear()
    assert stale.close_idle_servers(tmp_path / "ai", tmp_path / "run", environ) == []
    assert killed == ["ndf-run-ai-1"]
