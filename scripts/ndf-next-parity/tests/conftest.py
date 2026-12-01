"""機能の対応表のテストの前提。根の環境（`uv run --frozen --project . --all-extras pytest`）で、リポジトリの根から流す。

対応表のパッケージ（`parity`）をこのディレクトリの親から読めるようにする。根の環境で流すのは、対応表と実地の記録の形の
テスト（`test_table.py`・`test_field.py`）である。`test_skill_table.py`（根の環境に無い `ndf` を読む）と
`test_trial_probe.py`（削除済みの `plugins/ndf-next` を指す）の 2 ファイルは、根の `conftest.py` が収集から外す（#3692 の決定 8）。
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
