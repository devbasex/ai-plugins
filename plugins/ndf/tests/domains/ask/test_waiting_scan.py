"""`store.questions`: 回答待ちだけを探すときは終わった質問の中身を読まず、返す質問と並び順は全部を読むときと揃う（#7968）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.ask import files, store


def _keep(folder: Path, name: str, source: str = "ndf-ask:cost") -> str:
    return str(store.keep_question(folder, {"source": source, "question": name}, folder, None)["id"])


@pytest.fixture
def mixed(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """回答待ち・回答済み・取り下げ済みの質問と、回答待ちの学ぶ問いが混ざった保存先と、名前から ID への対応（出した順）。"""
    idents = {name: _keep(tmp_path, name) for name in ("回答済み", "待ち 1", "取り下げ済み")}
    idents["学ぶ問い"] = _keep(tmp_path, "学ぶ問い", "ndf-ask:learn")
    idents["待ち 2"] = _keep(tmp_path, "待ち 2")
    answer = {"option": "足す", "note": None, "by": "オーナー"}
    store.settle(tmp_path, idents["回答済み"], store.ANSWERED, answer)
    store.settle(tmp_path, idents["取り下げ済み"], store.RETRACTED, {"reason": "不要"})
    (tmp_path / "質問でないフォルダ").mkdir()
    return tmp_path, idents


def test_回答待ちだけを探すと_終わった質問は有無の確かめ_1_回だけで飛ばす(
    mixed: tuple[Path, dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, idents = mixed
    read: list[str] = []
    checked: list[str] = []
    read_json, exists = files.read_json, Path.exists

    def counted_read(path: Path) -> Any:
        read.append(path.parent.name)
        return read_json(path)

    def counted_exists(path: Path, **given: Any) -> bool:
        checked.append(path.parent.name)
        return exists(path, **given)

    monkeypatch.setattr(files, "read_json", counted_read)
    monkeypatch.setattr(Path, "exists", counted_exists)
    store.questions(folder, False)
    for name in ("回答済み", "取り下げ済み"):
        assert (read.count(idents[name]), checked.count(idents[name])) == (0, 1)


def test_回答待ちの質問を_学ぶ問いも含めて出した順に返す(mixed: tuple[Path, dict[str, str]]) -> None:
    folder, idents = mixed
    assert store.questions(folder, False) == [store.question_of(folder, idents[name]) for name in ("待ち 1", "学ぶ問い", "待ち 2")]


def test_全部を求めると_終わった質問も含めて出した順に返す(mixed: tuple[Path, dict[str, str]]) -> None:
    folder, idents = mixed
    found = store.questions(folder, True)
    assert found == [store.question_of(folder, ident) for ident in idents.values()]
    assert [q["state"] for q in found] == ["answered", "waiting", "retracted", "waiting", "waiting"]
