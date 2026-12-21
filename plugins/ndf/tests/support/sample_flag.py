"""フィーチャートグルのテストが使う見本のフラグ（`features.issue_digest`）。出荷する設定のスキーマに、テストの間だけ足す。

テストは `from sample_flag import flag_fixture` で読み、fixture の `flag` として使う。
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import pytest

from ndf.core import settings as core

KEY, ENV = "features.issue_digest", "NDF_FEATURE_ISSUE_DIGEST"
FLAG = {
    "type": "boolean",
    "default": False,
    "description": "変更の要約を Issue に書く工程を通るか",
    "x-ndf": {
        "scopes": ["user", "pc", "repo", "local", "launch"],
        "merge": "min",
        "since": "12.5.0",
        "on_since": None,
        "issue": 7001,
        "description_en": "Whether a change digest is written to the issue",
    },
}


def _forget() -> None:
    core._declared.cache_clear()
    core.definitions.cache_clear()


@pytest.fixture(name="flag")
def flag_fixture(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """スキーマに足した見本のフラグ。"""
    read, added = core._read_contract, copy.deepcopy(FLAG)

    def with_flag(rel: str) -> Any:
        data = read(rel)
        if rel == "schemas/ndf-settings/scoped-settings.schema":
            data["properties"]["features"]["properties"]["issue_digest"] = added
        return data

    monkeypatch.setattr(core, "_read_contract", with_flag)
    _forget()
    yield added
    _forget()
