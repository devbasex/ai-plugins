"""`ndf run` の中で作ったコンテナを Issue と結び付け、Issue が閉じたら消す（#6751）。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Iterable

from ndf.adapters.git import Completed
from ndf.core import places
from ndf.domains.worktree import container, docker_shim, issue_containers, outcomes


def test_コンテナを作る_docker_のコマンドにだけ_Issue_のラベルを足す() -> None:
    marks = {"ndf.issue": "7", "ndf.records": "/r"}
    extra = ["--label", "ndf.issue=7", "--label", "ndf.records=/r"]
    assert docker_shim.labelled(["run", "-d", "postgres"], marks) == ["run", *extra, "-d", "postgres"]
    assert docker_shim.labelled(["--context", "x", "create", "img"], marks) == ["--context", "x", "create", *extra, "img"]
    assert docker_shim.labelled(["ps", "-a"], marks) == ["ps", "-a"]
    assert docker_shim.labelled(["compose", "run", "app"], marks) == ["compose", "run", "app"]  # compose は compose_sweep が受け持つ
    assert docker_shim.labelled([], marks) == []


def test_差し込みは本物の_docker_へラベルを足して渡す(tmp_path: Path) -> None:
    """工程の子の PATH の先頭の差し込みが、`docker run` で直に作るコンテナに Issue のラベルを付ける。"""
    real = tmp_path / "real"
    real.mkdir()
    (real / "docker").write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n', encoding="utf-8")
    (real / "docker").chmod(0o755)
    area, folder = tmp_path / "scratch", tmp_path / "records"
    area.mkdir()
    env = docker_shim.shim_env(area, folder, 7, {"PATH": f"{real}{os.pathsep}/usr/bin:/bin"})

    done = subprocess.run(["docker", "run", "-d", "redis"], env={**os.environ, **env}, capture_output=True, text=True, check=True)

    assert done.stdout.split() == ["run", "--label", "ndf.issue=7", "--label", f"ndf.records={os.path.realpath(folder)}", "-d", "redis"]


class Docker:
    """docker の代わり。ラベルの付いたコンテナの表を持ち、`rm` を表へ反映する。"""

    def __init__(self, rows: list[tuple[str, str, str, str]]) -> None:
        self.rows = rows  # (ID, 記録の保存先のラベル, Issue のラベル, 名前)
        self.removed: list[str] = []

    def __call__(self, argv: list[str], cwd: Path | None, env: object) -> Completed:
        args = argv[1:]
        if args[0] == "ps":
            records = next(a for a in args if a.startswith("label=")).split("=", 2)[2]
            return Completed(0, "".join(f"{i}\t{n}\t{name}\n" for i, r, n, name in self.rows if r == records), "")
        self.removed.append(args[-1])
        return Completed(0, "", "")


def test_Issue_が閉じたコンテナだけを消し_ラベルの無いものとほかのリポジトリのものは見ない(main_repo: Path) -> None:
    main = main_repo
    mine = os.path.realpath(places.resolve("ndf-run", main))
    fake = Docker([("c1", mine, "7", "db-7"), ("c2", mine, "8", "db-8"), ("c3", "/other", "7", "other-7"), ("c4", mine, "", "x")])
    asked: list[set[int]] = []

    def closed(numbers: Iterable[int]) -> set[int]:
        asked.append(set(numbers))
        return {7}

    items = issue_containers.sweep(main, closed, container.Shell(runner=fake, docker="sh"))

    assert fake.removed == ["c1"]
    assert asked == [{7, 8}]
    assert items == [{"kind": issue_containers.KIND, "name": "db-7", "issue": 7, "result": outcomes.REMOVED, "reason": "Issue #7 が閉じた"}]
