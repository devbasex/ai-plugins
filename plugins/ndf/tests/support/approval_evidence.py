"""nd ランタイムが置く承認の証拠（nd-factory の `approval-evidence.schema.json` の形）を、テストの保存先に作る（#7162）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.ask import approval_proof

# 証拠を求めるかは `mode` のファイルだけで決まり、AI が自分で変えられる環境変数では外れない（#7163）
mission_sessions = pytest.mark.parametrize("mission", ["1", ""], ids=["ミッションのセッション", "環境変数を外した"])


class Proofs:
    """証拠の保存先。`mode` を置けば証拠を求める。"""

    def __init__(self, place: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.place = place
        monkeypatch.setattr(approval_proof, "PLACE", place)

    def demand(self) -> None:
        self.place.mkdir(exist_ok=True)
        (self.place / "mode").write_text("all\n")

    def put(self, request_id: str = "d" * 64, **changed: Any) -> None:
        """#7 の本番へのマージを承認した証拠を、`changed` の値に変えて置く。"""
        self.place.mkdir(exist_ok=True)
        proof = {
            "version": 1,
            "request_id": request_id,
            "kind": "release",
            "repository": "o/r",
            "issue": 7,
            "pull_request": None,
            "head": None,
            "answer": "approved",
            "answered_at": "2026-12-25T01:00:00Z",
        }
        (self.place / f"{request_id}.json").write_text(json.dumps(proof | changed))
