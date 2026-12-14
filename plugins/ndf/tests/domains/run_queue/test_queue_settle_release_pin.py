"""判断の回答のうちバージョンを出す扱いの現状固定（#6121 で `settle` から版上げの扱いを分ける前に固定した）。

判断の回答を写す `settle.settle_answer` から、出す・待たせる・問う・出さないの結果を確かめる。
"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.domains.queue import settle, settle_release, shape
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _rules(versioned: bool = True, release_pr: bool = True) -> dict[str, Any]:
    form = {"form": "service", "strategy": "merge_base_branch", "versioned": versioned, "release_pr": release_pr}
    return {"approval": {"production": False}, "phase": "initial", "release": form}


def _settle(judged: dict[str, Any], wishes: list[dict[str, Any]], **entry: Any) -> tuple[dict[str, Any], list[str]]:
    row = {**shape.new_entry(), **entry}
    return row, settle.settle_answer(Fake([]), MAIN, row, judged, wishes)


def test_要望の無い自動の_PATCH_は間隔を測るまで待たせる() -> None:
    entry, errors = _settle({"answer": answer(release="patch")}, [])
    assert errors == []
    assert (entry["release"], entry["release_held"], entry["release_ask"]) == ("patch", settle_release.UNMEASURED, None)


def test_版数を持たないリポジトリは種別を問わず_PATCH_ですぐ出す() -> None:
    entry, errors = _settle({"answer": answer(release="major"), "rules": _rules(versioned=False)}, [])
    assert errors == []
    assert (entry["release"], entry["release_held"], entry["release_ask"]) == ("patch", None, None)


def test_MINOR_は次のバージョンと量を添えた質問にする() -> None:
    entry, errors = _settle({"answer": answer(release="minor", evidence="機能を足した")}, [])
    assert errors == []
    ask = entry["release_ask"]
    assert (entry["release"], ask["level"], ask["since"], ask["lines"]) == (None, "minor", "v12.2.0", 1500)
    assert ask[settle_release.NEXT_VERSIONS] == {"patch": "12.2.1", "minor": "12.3.0", "major": "13.0.0"}
    assert ask["question"].startswith("minor でバージョン 12.3.0 を出すか（前のバージョン v12.2.0 から 1500 行・PR 1 本 #70）。")


def test_質問のバージョンを挙げた回答で質問を終えて出す() -> None:
    asked, _ = _settle({"answer": answer(release="minor")}, [])
    judged = {"answer": answer(release="minor", release_answered=True)}
    entry, errors = _settle(judged, [{"text": "12.3.0 で出す"}], release_ask=asked["release_ask"])
    assert errors == []
    assert (entry["release"], entry["release_ask"], entry["release_answer"]) == ("minor", None, "minor")


def test_質問のバージョンを挙げない回答は受け取らず質問を残す() -> None:
    asked, _ = _settle({"answer": answer(release="minor")}, [])
    judged = {"answer": answer(release="minor", release_answered=True)}
    entry, errors = _settle(judged, [{"text": "出す"}], release_ask=asked["release_ask"])
    assert errors == ["バージョンを出す質問への回答は、人の要望が質問のバージョン（12.3.0）を挙げていないので受け取らない"]
    assert (entry["release"], entry["release_ask"]) == (None, asked["release_ask"])


def test_版上げの_PR_を作らないリポジトリでは出さずに理由を残す() -> None:
    entry, errors = _settle({"answer": answer(release="patch"), "rules": _rules(release_pr=False)}, [])
    assert errors == ["このリポジトリの設定は版上げの PR を作らないので、patch の版上げを起動しない"]
    assert (entry["release"], entry["release_ask"], entry["release_answer"]) == (None, None, None)
