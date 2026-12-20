"""`ndf run` の AI の回答の `blocked`（#6339）: 空白だけなら進められたと扱い、理由があれば今までどおり止まる。

AI の起動（`call_ai`）は回答を返すだけの偽に差し替え、実の claude を使わない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest
from ndf.domains.run import outside as outside_module
from ndf.domains.run.ai import Called
from ndf.domains.run.outside import Failed, Outside
from ndf.domains.run.spend import Spend


def _ask(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: Optional[str]):
    answer = {"summary": "s", "pr_title": "t", "blocked": blocked, "unmet": [], "unmet_code": False, "approval_material": None}
    monkeypatch.setattr(outside_module, "call_talk", lambda *a, **k: Called(answer, Spend(0.5), None, None))
    return Outside(tmp_path, "o/r", "Read").ask("p", tmp_path, {"seconds": 30})


@pytest.mark.parametrize("blocked", ["\n", " ", " \n\t ", "", None])
def test_blocked_が空白だけなら進められないと扱わない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: Optional[str]) -> None:
    got = _ask(tmp_path, monkeypatch, blocked)
    assert (got.summary, got.title) == ("s", "t")


def test_理由のある_blocked_は止まり_理由が残る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(Failed, match="受け入れ条件が読めない"):
        _ask(tmp_path, monkeypatch, "\n受け入れ条件が読めない\n")
