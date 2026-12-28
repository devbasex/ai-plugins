"""`ndf run` の AI の回答の `blocked`（#6339・#6757・#7067・#7507）: 理由の文がどこにも無ければ進められたと扱い、理由があれば止まる。

AI の起動（`call_ai`）は回答を返すだけの偽に差し替え、実の claude を使わない。
"""

from __future__ import annotations

import re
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


@pytest.mark.parametrize(
    "blocked", ['{"reason": null}', '{"reason": ""}', '{"reason": " \\n"}', "{}", "[]", "null", '""', '\n{"a": {"b": [null, ""]}}\n']
)
def test_blocked_が理由の値を持たない_JSON_なら進められないと扱わない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: str
) -> None:
    got = _ask(tmp_path, monkeypatch, blocked)
    assert (got.summary, got.title) == ("s", "t")


@pytest.mark.parametrize(
    "blocked",
    ["{{null}}", "{null}", "<null>", "[none]", '"null"', "`None`", "「null」", "__NULL__", "\n{{ null }}\n", "none", "nil", "<undefined>"],
)
def test_blocked_が値の無いことを表す語を記号で囲んだだけなら進められないと扱わない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: str
) -> None:
    got = _ask(tmp_path, monkeypatch, blocked)
    assert (got.summary, got.title) == ("s", "t")


@pytest.mark.parametrize(
    "blocked",
    [
        '{"$null": true}',  # 利用先の build が 2 回続けて止まった実例（#7507）
        '{"$null": "true"}',
        '{"reason": "null"}',
        '{"reason": "{{null}}", "code": 0}',
        '{"blocked": false}',
        '"{\\"$null\\": true}"',
        "false",
        "0",
        "{{}}",
        "-",
    ],
)
def test_blocked_のどこにも理由の文が無ければ進められないと扱わない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: str) -> None:
    got = _ask(tmp_path, monkeypatch, blocked)
    assert (got.summary, got.title) == ("s", "t")


@pytest.mark.parametrize(
    "blocked", ["API が null を返すので進められない", "null が返る", "{{null}} が返る", "値が <null>", "nullable", "null none", "{{token}}"]
)
def test_理由の文に値の無いことを表す語があっても止まり_理由が残る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: str) -> None:
    with pytest.raises(Failed, match=re.escape(blocked)):
        _ask(tmp_path, monkeypatch, blocked)


@pytest.mark.parametrize(
    "blocked",
    [
        '{"reason": "権限が無い"}',
        '{"reason": null, "detail": ["権限が無い"]}',
        '{"blocked": true, "reason": "権限が無い"}',
        '"権限が無い"',
        '{"reason": 権限が無い',
    ],
)
def test_理由のある_JSON_の_blocked_は止まり_理由が残る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: str) -> None:
    with pytest.raises(Failed, match="権限が無い"):
        _ask(tmp_path, monkeypatch, blocked)


def test_理由のある_blocked_は止まり_理由が残る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(Failed, match="受け入れ条件が読めない"):
        _ask(tmp_path, monkeypatch, "\n受け入れ条件が読めない\n")
