"""`ndf route` が、利用者が渡したマージの方式にだけ `--require-method` を足す（補った方式は merge queue の方式に従う。#5133）。"""

from __future__ import annotations

import pytest

from ndf.core import route


def test_a_given_merge_method_is_required_and_a_filled_in_one_is_not(monkeypatch: pytest.MonkeyPatch) -> None:
    t = route.templates()["merge"]
    monkeypatch.setattr(route, "default_merge_method", lambda *a, **k: "squash")
    given = route.derived_merge_method(t, {"repo": "/r", "base": "main", "merge_method": "merge"})
    assert given[route.METHOD_REQUIRE] == [route.REQUIRE_METHOD_FLAG]
    filled = route.derived_merge_method(t, {"repo": "/r", "base": "main"})
    assert filled["merge_method"] == "squash" and route.METHOD_REQUIRE not in filled
    # 前の試行が補って記録した方式（呼び手が空の並びを添える）は、利用者が選んだ方式として扱わない
    held = route.derived_merge_method(t, {"repo": "/r", "base": "main", "merge_method": "squash", route.METHOD_REQUIRE: []})
    assert held[route.METHOD_REQUIRE] == []
