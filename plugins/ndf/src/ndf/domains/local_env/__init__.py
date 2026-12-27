"""ローカル検証環境（所有PC の中で動かすアプリの一式。#7356）。

環境定義 `.ndf/local-env.json` から、プロジェクトに 1 つの環境を立てる。もう動いている手元の環境に作業場所の変更を載せる
`ndf worktree localenv` とは別で、こちらは環境そのものを作る。

- `definition`: 環境定義を読み、受けてよい形かを確かめる
- `compose`: 環境定義から compose の定義を作る（純粋な関数）
- `state`: コンテナの一覧から環境の状態を決める（純粋な関数）
- `source`: 環境へ渡すコードの一覧と、その tar
- `engine`: 本人の Docker での立ち上げ・状態・停止・削除
- `nd_app`: nd-factory の `nd-app` があるときに、同じ操作を渡す
- `cli`: `ndf local-env` のサブコマンド
"""

from __future__ import annotations


class LocalEnvError(Exception):
    """進められない。`kind` は停止理由の種類（`contracts/causes/`）。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
