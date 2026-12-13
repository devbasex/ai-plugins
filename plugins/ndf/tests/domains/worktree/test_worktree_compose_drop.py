"""`container.Shell.drop_compose`: 作業場所で立った compose の環境をラベルで探し、コンテナ・ネットワーク・ボリューム・イメージまで消す（#5859）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.adapters.git import Completed
from ndf.domains.worktree import container

LABEL = "label=com.docker.compose.project="


class Docker:
    """docker の代わり。`ps -a` には (プロジェクト, 作業ディレクトリ) の一覧を返し、ラベルで絞った一覧にはプロジェクトの ID を返す。"""

    def __init__(self, rows: list[tuple[str, str]], fail: str = "") -> None:
        self.rows = rows
        self.fail = fail
        self.removed: list[list[str]] = []

    def __call__(self, argv: list[str], cwd: Path | None, env: Any) -> Completed:
        args = argv[1:]
        if args[:2] == ["ps", "-a"]:
            return Completed(0, "".join(f"{p}\t{w}\n" for p, w in self.rows), "")
        if args[0] in ("rm", "rmi") or args[1:2] == ["rm"]:
            self.removed.append(args)
            return Completed(1 if args[0] == self.fail else 0, "", "")
        label = next((a for a in args if a.startswith(LABEL) or a.startswith("reference=")), "")
        project = label.removeprefix(LABEL).removeprefix("reference=").removesuffix("-*")
        kind = "image" if args[0] == "images" else args[0] if args[0] in ("network", "volume") else "c"
        return Completed(0, f"{project}-{kind}\n", "")


def _shell(docker: Docker) -> container.Shell:
    return container.Shell(runner=docker, docker="sh")


def test_作業場所の下を作業ディレクトリに持つプロジェクトだけを_コンテナから順に消す(tmp_path: Path) -> None:
    tree = tmp_path / ".worktrees/run/942"
    docker = Docker([("942", str(tree)), ("942", str(tree / "sub")), ("other", str(tmp_path / "x"))])
    said = _shell(docker).drop_compose(tree)
    assert said == ["compose の環境 942 を消した"]
    assert docker.removed == [
        ["rm", "-f", "942-c"],
        ["network", "rm", "942-network"],
        ["volume", "rm", "-f", "942-volume"],
        ["rmi", "-f", "942-image"],
    ]


def test_ほかの作業ディレクトリにも同じ名前のコンテナがあれば消さない(tmp_path: Path) -> None:
    tree = tmp_path / "942"
    docker = Docker([("942", str(tree)), ("942", str(tmp_path / "elsewhere/942"))])
    said = _shell(docker).drop_compose(tree)
    assert docker.removed == []
    assert said == ["compose の環境 942 はほかの作業ディレクトリのコンテナも持つので残した"]


def test_消せなかった種類を知らせる(tmp_path: Path) -> None:
    docker = Docker([("942", str(tmp_path))], fail="rmi")
    assert _shell(docker).drop_compose(tmp_path) == ["compose の環境 942 を消した（イメージの削除に失敗した）"]


def test_実行系が無ければ何もしない(tmp_path: Path) -> None:
    docker = Docker([("942", str(tmp_path))])
    assert container.Shell(runner=docker, docker="no-such-docker-cmd").drop_compose(tmp_path) == []
    assert docker.removed == []
