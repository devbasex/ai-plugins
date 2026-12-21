"""`ndf beginner`（学年の漢字の表と、文の検査）と設定 `beginner.stage`（#6699）。"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from ndf import contracts
from ndf.contracts import result
from ndf.core import settings
from ndf.domains.ask import beginner

KEY = "beginner.stage"


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, Any]]:
    code = beginner.main(list(argv))
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert result.errors(got, code) == []
    return code, got


@pytest.mark.parametrize(
    ("stage", "count"),
    [("grade2", 240), ("grade3", 440), ("grade4", 642), ("grade5", 835), ("grade6", 1026), ("starter", 2136), ("familiar", 2136)],
)
def test_kanji_returns_the_number_of_characters_in_the_official_tables(capsys, stage: str, count: int):
    code, got = _run(capsys, "kanji", "--stage", stage)
    chars = got["metrics"]["chars"]
    assert (code, got["metrics"]["count"], len(chars), len(set(chars))) == (0, count, count, count)
    assert len(got["metrics"]["sources"]) == 2


def test_check_lists_the_kanji_outside_the_table_of_the_stage(capsys, tmp_path: Path):
    text = tmp_path / "text.txt"
    text.write_text("犬が走る。\nゲームを公開して、使用許諾を見る。\n", encoding="utf-8")
    code, got = _run(capsys, "check", "--stage", "grade2", "--file", str(text))
    assert (code, got["cause"]["kind"], got["metrics"]["outside"]) == (1, "check_failed", 4)
    assert [(i["char"], i["line"], i["column"]) for i in got["items"]] == [("開", 2, 6), ("使", 2, 10), ("許", 2, 12), ("諾", 2, 13)]
    # 学年が上がると、表に入った字は挙げない
    assert [i["char"] for i in _run(capsys, "check", "--stage", "grade5", "--file", str(text))[1]["items"]] == ["諾"]


def test_check_passes_a_text_from_the_standard_input_inside_the_table(capsys, monkeypatch: pytest.MonkeyPatch):
    # 填・叱・剥・頬は、常用漢字表が使ってよいとする字体
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO("諾否を装填し、叱り、剥がす頬 ABC、時々".encode())))
    code, got = _run(capsys, "check", "--stage", "starter")
    assert (code, got["items"]) == (0, [])


def test_check_stops_when_the_file_is_missing(capsys, tmp_path: Path):
    code, got = _run(capsys, "check", "--stage", "starter", "--file", str(tmp_path / "none"))
    assert (code, got["cause"]["kind"]) == (2, "invalid")


def test_the_enum_of_the_setting_is_in_the_order_of_the_stage_rows():
    rows = contracts.load_json("beginner/stages.json")["stages"]
    assert settings.definition(KEY).schema["enum"] == [row["stage"] for row in rows]


def _resolve(tmp_path: Path, user: str | None, pc: str | None, launch: str = "") -> settings.Resolved:
    folder = tmp_path / "ndf" / "settings"
    folder.mkdir(parents=True)
    for scope, stage in (("user", user), ("pc", pc)):
        if stage is not None:
            (folder / f"{scope}.json").write_text(json.dumps({"version": 1, "beginner": {"stage": stage}}), encoding="utf-8")
    return settings.Settings(None, None, {"XDG_CONFIG_HOME": str(tmp_path), "NDF_BEGINNER_STAGE": launch}).resolve(KEY)


@pytest.mark.parametrize(
    ("user", "pc", "launch", "value", "scope"),
    [
        (None, None, "", None, "default"),
        ("grade3", "familiar", "", "grade3", "user"),
        ("starter", "familiar", "", "starter", "user"),  # 字の順では familiar が小さい
        ("starter", None, "grade6", "grade6", "launch"),
        ("grade2", None, "starter", "grade2", "user"),
        ("starter", None, "expert", "starter", "user"),  # 知らない段階は使わない
    ],
)
def test_the_earliest_stage_in_the_enum_wins(tmp_path: Path, user, pc, launch, value, scope):
    got = _resolve(tmp_path, user, pc, launch)
    assert (got.value, got.scope) == (value, scope)


def test_a_later_stage_is_reported_as_larger(tmp_path: Path):
    got = _resolve(tmp_path, "grade3", "familiar")
    assert [(u.written.scope, u.written.value, u.reason) for u in got.unused] == [("pc", "familiar", "larger")]


def test_the_repository_cannot_hold_the_stage():
    assert "repo" not in settings.definition(KEY).rules.scopes
