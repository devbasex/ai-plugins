"""バージョンを出す質問へ、質問の後に届いたバージョン種別だけの回答を受け取り、断ったら `--status` に理由を出す（#6880）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from ndf.domains.queue import settle, settle_release, shape, status

from .test_queue_plan import MAIN, Fake, answer

ASKED_AT = "2026-12-21T01:00:00+00:00"
BEFORE_ASK, AFTER_ASK = "2026-12-21T00:59:59+00:00", "2026-12-21T01:00:01+00:00"


def _asked() -> dict[str, Any]:
    """minor（12.3.0）を出すかを問うている計画。質問を出した時刻は `ASKED_AT`。"""
    entry = shape.new_entry()
    assert settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(release="minor")}, []) == []
    entry["release_ask"][settle_release.ASKED_AT] = ASKED_AT
    return entry


def _reply(entry: dict[str, Any], text: str, at: Optional[str], level: str = "minor") -> list[str]:
    wish = {"text": text, **({"at": at} if at is not None else {})}
    return settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(release=level, release_answered=True)}, [wish])


def _release_item(entry: dict[str, Any]) -> dict[str, Any]:
    items = status._release_items(MAIN, entry)
    assert len(items) == 1
    return items[0]


@pytest.mark.parametrize("text", ["MINOR で出す", "minor で出す"])
def test_質問の後に届いた質問と同じ種別の回答を受け取って出す(text: str) -> None:
    entry = _asked()
    assert _reply(entry, text, AFTER_ASK) == []
    assert (entry["release_ask"], entry["release"], entry["release_answer"]) == (None, "minor", "minor")


@pytest.mark.parametrize(
    ("text", "at", "level"),
    [
        ("MINOR で出す", BEFORE_ASK, "minor"),  # 質問より前に届いた
        ("MINOR で出す", None, "minor"),  # 届いた時刻を持たない
        ("MAJOR で出す", AFTER_ASK, "major"),  # 質問と違う種別
        ("MAJOR で出す", AFTER_ASK, "minor"),  # 判断の AI が読み違えても、要望が質問の種別を挙げていない
    ],
)
def test_質問より前か種別が違う回答は断り_status_の版上げの項目に理由と例を出す(text: str, at: Optional[str], level: str) -> None:
    entry = _asked()
    errors = _reply(entry, text, at, level)
    assert len(errors) == 1 and "受け取らない" in errors[0]
    assert (entry["release"], entry["release_ask"]["level"]) == (None, "minor")
    item = _release_item(entry)
    assert item[settle_release.REFUSED].startswith(errors[0])
    assert "受け取れる文の例「12.3.0 で出す」「minor で出す」" in item[settle_release.REFUSED]


def test_同じ質問を作り直しても出した時刻と断った理由を引き継ぎ_材料が変われば取り直す() -> None:
    entry = _asked()
    _reply(entry, "MINOR で出す", BEFORE_ASK)
    refused = entry["release_ask"][settle_release.REFUSED]
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(release="minor")}, [])  # 次の判断で質問を作り直す
    assert (entry["release_ask"][settle_release.ASKED_AT], entry["release_ask"][settle_release.REFUSED]) == (ASKED_AT, refused)
    entry["release_ask"][settle_release.NEXT_VERSIONS] = {"minor": "12.4.0"}  # 前の質問は別のバージョンを問うていた
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(release="minor")}, [])
    assert entry["release_ask"][settle_release.ASKED_AT] > ASKED_AT and settle_release.REFUSED not in entry["release_ask"]


def test_版上げの項目は出すバージョンを_version_に持つ() -> None:
    entry = _asked()
    assert _release_item(entry)["version"] == "12.3.0"
    entry = shape.new_entry()
    entry["release_run"] = shape.release_row("minor", shape.WAITING, approval={"version": "12.3.0", "pr": "https://github.com/o/r/pull/19"})
    assert _release_item(entry)["version"] == "12.3.0"
    entry["release_run"] = shape.release_row("patch", shape.RUNNING)
    assert _release_item(entry)["version"] is None
