"""現状固定テスト（#8143）: 番号ごとの記録の、ファイルの場所・読み・消しの今の振る舞い。

期待値の根拠は、場所・読み・消しを 1 か所にまとめる前の実装の出力である。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import check_notes
from ndf.domains.run import check_waits, halt, outage, queue_slot, queued, stops

STOP = stops.no_change_note()


def _files(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def _put(folder: Path, place: str, content: str) -> None:
    path = folder / place
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


@pytest.mark.parametrize(
    ("write", "place"),
    [
        (lambda folder: stops.write(folder, [7], STOP, "文"), "stops/7.json"),
        (lambda folder: queued.write(folder, [7]), "not_started/7.json"),
        (lambda folder: halt.request(folder, 7), "halts/7.json"),
        (lambda folder: queue_slot.hold_slot(folder, 7), "queue-slots/7.json"),
        (lambda folder: check_notes.write_checks(folder, 7, {"a": 1}), "issue-checks/7.json"),
        (lambda folder: check_waits.teller(folder, 7)("待ち"), "check-waits/7.json"),
        (lambda folder: check_waits.teller(folder, check_waits.RELEASE)("待ち"), "check-waits/release-merge.json"),
    ],
)
def test_記録は種類のディレクトリに名前ごとの_1_ファイルで置く(tmp_path: Path, write: Callable[[Path], None], place: str) -> None:
    write(tmp_path)
    assert _files(tmp_path) == [place]


def test_接続を待つマーカーは_待つ間だけ置き_例外で抜けても消す(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError), outage.noted(tmp_path, 7, outage.AI):
        assert _files(tmp_path) == ["outages/7.json"]
        raise RuntimeError
    assert _files(tmp_path) == []


@pytest.mark.parametrize(
    ("write", "delete", "folder_name"),
    [
        (lambda folder, numbers: stops.write(folder, numbers, STOP, "文"), stops.unset, stops.FOLDER),
        (queued.write, queued.dequeue, queued.FOLDER),
    ],
)
def test_渡した番号の記録だけを消し_無い番号は飛ばす(tmp_path: Path, write: Any, delete: Any, folder_name: str) -> None:
    delete(tmp_path, [7])  # ディレクトリがまだ無い
    write(tmp_path, [7, 8, 9])
    delete(tmp_path, [7, 9, 100])
    assert _files(tmp_path) == [f"{folder_name}/8.json"]


def test_止める求めは消すと無くなり_もう一度消しても失敗しない(tmp_path: Path) -> None:
    halt.request(tmp_path, 7)
    halt.request(tmp_path, 8)
    halt.withdraw_request(tmp_path, 7)
    halt.withdraw_request(tmp_path, 7)
    assert (halt.requested(tmp_path, 7), halt.requested(tmp_path, 8)) == (False, True)


@pytest.mark.parametrize("content", ["{書きかけ".encode(), b"[]", b"\xff"])
def test_読めない止める求めは_理由も求めた時刻も返さない(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / halt.FOLDER / "7.json"
    path.parent.mkdir()
    path.write_bytes(content)
    assert (halt.read(tmp_path, 7), halt.requested_since(tmp_path, 7), halt.requested(tmp_path, 7)) == (None, None, True)


@pytest.mark.parametrize(
    ("read", "folder_name", "good"),
    [(stops.read, stops.FOLDER, STOP), (queued.read, queued.FOLDER, {"order": 0})],
)
def test_番号ごとの読みは_ファイル名の順に返し_番号でない名前と壊れた記録と種類の違う記録を読まない(
    tmp_path: Path, read: Any, folder_name: str, good: dict[str, Any]
) -> None:
    assert read(tmp_path) == {}  # ディレクトリがまだ無い
    for name in ("9", "10", "8", "memo"):
        _put(tmp_path, f"{folder_name}/{name}.json", json.dumps({**good, "name": name}))
    for name, content in {"1": "{書きかけ", "2": "[]", "3": "{}"}.items():
        _put(tmp_path, f"{folder_name}/{name}.json", content)
    _put(tmp_path, f"{folder_name}/4.tmp", json.dumps(good))
    assert list(read(tmp_path).items()) == [(n, {**good, "name": str(n)}) for n in (10, 8, 9)]
    assert read(tmp_path, [9, 1, 100]) == {9: {**good, "name": "9"}}


def test_接続を待つマーカーの読みは_壊れた記録とほかのマシンの記録を読まない(tmp_path: Path) -> None:
    with outage.noted(tmp_path, 7, outage.AI), outage.noted(tmp_path, 8, outage.TRACKER):
        mark = json.loads((tmp_path / outage.FOLDER / "7.json").read_text(encoding="utf-8"))
        _put(tmp_path, f"{outage.FOLDER}/9.json", json.dumps({**mark, "host": "別のマシン"}))
        _put(tmp_path, f"{outage.FOLDER}/10.json", "{書きかけ")
        found = outage.waiting_marks(tmp_path)
    assert {number: note["waiting"]["place"] for number, note in found.items()} == {7: outage.AI, 8: outage.TRACKER}
    assert outage.waiting_marks(tmp_path / "無い") == {}


def test_スロットの状態は_番号ごとに読み_計画の外で始めたときだけ消す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    queue_slot.hold_slot(tmp_path, 7)
    monkeypatch.setenv(queue_slot.ENV, "1")
    queue_slot.forget_stale(tmp_path, 7)
    assert (queue_slot.slot_state(tmp_path, 7), queue_slot.slot_state(tmp_path, 8)) == (queue_slot.HELD, None)
    monkeypatch.delenv(queue_slot.ENV)
    queue_slot.forget_stale(tmp_path, 7)
    queue_slot.forget_stale(tmp_path, 7)
    assert queue_slot.slot_state(tmp_path, 7) is None


def test_確かめの覚えは番号ごとに読み_無いか壊れていれば空(tmp_path: Path) -> None:
    check_notes.write_checks(tmp_path, 7, {"a": 1})
    _put(tmp_path, f"{check_notes.FOLDER}/8.json", "{書きかけ")
    assert [check_notes.read_checks(tmp_path, number) for number in (7, 8, 9)] == [{"a": 1}, {}, {}]


@pytest.mark.parametrize("name", [7, check_waits.RELEASE])
def test_チェックの待ちは名前ごとに読み_理由が無くなれば消す(tmp_path: Path, name: Any) -> None:
    tell = check_waits.teller(tmp_path, name)
    tell(None)
    tell("待ち")
    waiting = check_waits.checks_waiting(tmp_path, name)
    assert waiting is not None and waiting["reason"] == "待ち"
    tell(None)
    assert (check_waits.checks_waiting(tmp_path, name), _files(tmp_path)) == (None, [])
