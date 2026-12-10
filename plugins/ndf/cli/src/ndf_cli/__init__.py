"""導入済みの NDF のプラグインを探して `bin/ndf` を呼ぶランチャー（#5214）。

標準ライブラリだけを読み、NDF の本体を import しない（入れた先にはこのパッケージしか無い）。ファイルを読むだけで書かない。
責務ごとのモジュール: 起動（`launch`）・Claude Code の判定（`claude`）・Codex の判定（`codex`）と信頼（`codex_trust`）・
設定のファイルの読み取り（`sources`）・保存先（`places`）・調べた結果の形（`report`）・中身のダイジェスト（`digest`）・消えた作業ディレクトリの案内（`cwd_missing`。`bin/start.py` も読む）。
`ndf` が PATH に無いセッションでは、`python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self install` で直に打つ。
"""

import os
import sys

if __name__ == "__main__":
    # 台本として直に打たれた。`-I` では台本のディレクトリが sys.path に入らないので、自分の親（cli/src）を先頭に足し、
    # PEP 366 のとおり自分のパッケージの名前を決めて、兄弟のモジュールを相対 import で読む。
    # リンクはたどらない（入れ元の判定 `launch.origin` が見るのと同じパス）
    # `-I` はバイトコードの書き込みを止めないので、兄弟を読む前に止め、プラグインのディレクトリへ `__pycache__` を作らない
    sys.dont_write_bytecode = True
    _package = os.path.dirname(os.path.abspath(__file__))
    sys.path.insert(0, os.path.dirname(_package))
    __package__ = os.path.basename(_package)
    from .launch import main

    sys.exit(main())
