"""前のバージョンの保存先（`<git の共通ディレクトリ>/ndf/`）でプランを流すプロセス（`test_runner` が子プロセスで起動する）。

引数: <リポジトリ> <旧位置の保存先> <旧位置の状態の保存先> <プランのパス>。承認の回答の待ちに入ったら、結果を出して抜ける。
"""

from __future__ import annotations

import sys
from pathlib import Path

from ndf.core import durable, places
from ndf.core.plan import cli, runner


def main() -> None:
    repo, root, state_dir, plan = (Path(a) for a in sys.argv[1:5])
    # 前のバージョンは移し替えも読み替えも持たず、作業場所の保存先を状態の保存先の隣に置いた
    places._ensure_migrated = lambda _cwd: None
    durable._relocation_of = lambda _root: None
    places.prepare = lambda _name, _cwd, env=None: root.parent / "work"
    inv = runner.prepare(root, plan, None, str(state_dir), repo)
    runner.advance(root, inv, None, cli._exit_with)


if __name__ == "__main__":
    main()
