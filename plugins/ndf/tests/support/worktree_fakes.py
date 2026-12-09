"""worktree のテスト環境の補助: 実行系を差し替えた `FakeShell`、`.ndf/worktree.json` を書いてコミットする `declare`、compose のテスト環境を用意する `compose_testenv_targets`。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Mapping, Optional

from ndf.adapters.git import Completed
from ndf.domains.worktree import container, create, testenv


def declare(main: Path, run_git: Callable, extra: dict) -> None:
    decl = {"version": 1, **extra}
    (main / ".ndf" / "worktree.json").write_text(json.dumps(decl), encoding="utf-8")
    run_git(main, "add", "-A")
    run_git(main, "commit", "-q", "-m", "declare")
    run_git(main, "push", "-q", "origin", "develop")  # worktree は origin のベースブランチから切る（create の起点）


def compose_testenv_targets(
    main: Path, run_git: Callable, branches: list[str], fake: FakeShell, e2e: dict, shared_store: Optional[dict] = None
) -> list[testenv.Target]:
    """compose のテスト環境を宣言し、ブランチごとに worktree を作ってテスト環境の対象を返す（`shared_store` は渡したときだけ書く）。"""
    (main / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    section: dict = {"port_band": [20000, 21000], "port_roles": {"http": 1}, "shared_network": "ndf-shared",
                     "test_kinds": {"e2e": e2e}}  # fmt: skip
    if shared_store is not None:
        section["shared_store"] = shared_store
    declare(main, run_git, {"localenv": {"kind": "compose", "compose_files": ["compose.yml"]}, "testenv": section})
    out = []
    for branch in branches:
        t = testenv.target(create.create(main, branch).path, fake.shell())
        assert t is not None
        out.append(t)
    return out


class FakeShell:
    """コマンドを起動せずに記録し、決めた出力を返す（`docker ps` はコンテナの名前、`readlink` はリンク先）。"""

    def __init__(self, outputs: Optional[dict[str, Completed]] = None) -> None:
        self.calls: list[tuple[list[str], Optional[Path], dict]] = []
        self.outputs = outputs if outputs is not None else {}

    def runner(self, argv: list[str], cwd: Optional[Path], env: Optional[Mapping[str, str]]) -> Completed:
        self.calls.append((argv, cwd, dict(env) if env else {}))
        key = " ".join(argv[1:3])
        return self.outputs[key] if key in self.outputs else Completed(0, "", "")

    def attached(self, argv: list[str], cwd: Optional[Path], env: Optional[Mapping[str, str]]) -> int:
        self.calls.append((argv, cwd, dict(env) if env else {}))
        return 3

    def shell(self) -> container.Shell:
        return container.Shell(runner=self.runner, attached=self.attached, docker="true")
