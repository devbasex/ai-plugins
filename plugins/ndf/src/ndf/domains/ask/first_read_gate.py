"""人へ出す文を初見の AI に読ませる口（#7827）。読ませる文を組み、AI を呼ぶ `queue.first_read_call` を名前で読んで渡す。

`queue` は `ask` より上の層で `ask` を読むので、逆向きの import を持たない（`ndf.cli` と同じ形。依存の向き: checks/children.json）。
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.domains.ask import brief, verify
from ndf.domains.ask.first_read import Outcome, Request

_CALLER = "ndf.domains.queue.first_read_call"


def request_of(folder: Path, main: Path, key: str, question: Mapping[str, Any], language: str) -> Request:
    """人へ出す全体の形の質問か検証リクエスト（残す形）`question` を確かめるリクエスト。"""
    return Request(folder, main, key, brief.reading_sections(question), language, question.get("kind") == verify.KIND)


def read(request: Request) -> Outcome:
    """リクエストを初見の AI に 1 回読ませた結果。"""
    outcome: Outcome = importlib.import_module(_CALLER).check_first_read(request)
    return outcome
