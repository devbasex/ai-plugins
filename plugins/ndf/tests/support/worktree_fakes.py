"""worktree のテスト環境の補助: 実行系を差し替えた `FakeShell` と、`.ndf/worktree.json` を書いてコミットする `declare`。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Mapping, Optional

from ndf.adapters.git import Completed
from ndf.domains.worktree import container


def declare(main: Path, run_git: Callable, extra: dict) -> None:
    decl = {"version": 1, **extra}
    (main / ".ndf" / "worktree.json").write_text(json.dumps(decl), encoding="utf-8")
    run_git(main, "add", "-A")
    run_git(main, "commit", "-q", "-m", "declare")
    run_git(main, "push", "-q", "origin", "develop")  # worktree は origin のベースブランチから切る（create の起点）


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
