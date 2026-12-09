"""画面モックの判定（`ndf records design mock`。#5459 の詳細設計の「画面モックの判定」）。

設定・設計書の本文・触るファイル・`mock/` のファイル名から、画面を変えるか・載せる画像・不足を決める。
ファイル・git・GitHub を読まない（読み書きは `screen_mock` が持つ）。
"""

from __future__ import annotations

from typing import Optional

from ndf import contracts
from ndf.domains.records import files

# 設定のファイル（保存先の表 ndf-files の行）と、形を決めるスキーマ（`contracts/schemas/ndf-settings/<行の id>.schema.json`）
SETTINGS_ID = "design-settings"
SETTINGS_SCHEMA = contracts.schema_path(f"ndf-settings/{SETTINGS_ID}")


class MockError(Exception):
    """設定や中身を読めない（結果の `precondition`）。"""


def settings_of(text: Optional[str]) -> Optional[tuple[str, ...]]:
    """`.ndf/design.json` の本文から画面のパターンを書いた順で返す。ファイル（`text` が None）か `screen_mock` が無ければ None（検査は無効）。

    JSON として読めないか、スキーマに合わなければ `MockError`（読めない設定を無効とみなさない）。
    """
    if text is None:
        return None
    where = files.relpath(SETTINGS_ID)
    try:
        doc = contracts.parse_json(text)
    except (ValueError, contracts.ContractError) as e:
        raise MockError(f"{where} が JSON でない（{e}）") from e
    errs = contracts.schema_errors(doc, SETTINGS_SCHEMA)
    if errs:
        raise MockError(f"{where} がスキーマ {SETTINGS_SCHEMA} に合わない: {'; '.join(errs)}")
    found = doc.get("screen_mock")
    return None if found is None else tuple(found["paths"])
