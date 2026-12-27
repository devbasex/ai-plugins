"""記録の形の番号（`contracts/record-format.json`）の上げ忘れを落とす（#7450）。

記録の形の定義（内部データのスキーマ・コードが持つ形の番号・`ndf run` と計画の記録の項目と型）を集め、スナップショット `record_format.json` と比べる。

- スナップショットにある定義を変えるか消したら、`record-format.json` の `writes` と `reads.to` を 1 つ上げてからスナップショットを作り直す
- 定義を足しただけなら、番号を上げずにスナップショットを作り直す。読み手は知らない項目を受け流し、無い項目を始めの値で補うためである

スナップショットは `uv run --project plugins/ndf python plugins/ndf/tests/domains/run_queue/test_record_format.py` で作り直す。
スナップショットにある定義が変わっていて `writes` を上げていなければ、作り直さずに理由を出す。
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

PLUGIN = Path(__file__).resolve().parents[3]
if __name__ == "__main__":  # pytest は設定の pythonpath で読む
    sys.path.insert(0, str(PLUGIN / "src"))

import pytest

from ndf import identity
from ndf.adapters import write_gate
from ndf.core import durable
from ndf.domains.project import analysis_record
from ndf.domains.queue import carry, shape
from ndf.domains.run import flow

NUMBERS = PLUGIN / "contracts/record-format.json"
SCHEMAS = PLUGIN / "contracts/schemas/internal"
KEPT = Path(__file__).with_name("record_format.json")
# 値の形を変えない、説明だけのキー
WORDS = ("title", "description", "$comment", "examples")

Definitions = dict[str, Any]


def _structure(node: Any) -> Any:
    """スキーマから説明だけのキーを除いたもの。文字列の `title` などだけを除き、同じ名前の項目（値は辞書）は残す。"""
    if isinstance(node, dict):
        return {k: _structure(v) for k, v in node.items() if not (k in WORDS and not isinstance(v, dict))}
    return [_structure(v) for v in node] if isinstance(node, list) else node


def _schema_digest(path: Path) -> str:
    text = json.dumps(_structure(json.loads(path.read_text(encoding="utf-8"))), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def definitions(schemas: Path = SCHEMAS) -> Definitions:
    """今のコードの、記録の形の定義（名前 → 値）。"""
    numbers = {
        "状態の保存先": identity.FORMAT_VERSION,
        "チェックアウトの保存先": durable.STORE_FORMAT,
        "耐久ワークフローの呼び出しの順": durable.FORMAT,
        "耐久ワークフローの表（DBOS）": durable._schema(),
        "GitHub への書き込みの間隔": write_gate.RECORD_VERSION,
        "解析の記録": analysis_record.RECORD_VERSION,
        "書き出した記録のファイル": carry.FILE_FORMAT,
    }
    items = {"ndf run の記録": flow.first_record(0), "計画": shape.initial(), "計画のリポジトリ": shape.new_entry()}
    return {
        **{f"番号/{name}": number for name, number in numbers.items()},
        **{f"スキーマ/{p.name}": _schema_digest(p) for p in schemas.glob("*.json")},
        **{f"{where}/{key}": type(value).__name__ for where, record in items.items() for key, value in record.items()},
    }


def missing_bump(numbers: dict[str, Any], kept: dict[str, Any], now: Definitions) -> str | None:
    """番号 `numbers` を直さないとスナップショット `kept` を作り直せない理由。無ければ None。"""
    writes, reads = numbers["writes"], numbers["reads"]
    if not 1 <= reads["from"] <= writes <= reads["to"]:
        return "reads の範囲に writes が入っていない"
    changed = sorted(name for name, value in kept["definitions"].items() if now.get(name) != value)
    if changed and writes <= kept["writes"]:
        return f"記録の形の定義が変わった（{'・'.join(changed)}）。{NUMBERS.name} の writes と reads.to を 1 つ上げてからスナップショットを作り直す"
    return None


def problem(numbers: dict[str, Any], kept: dict[str, Any], now: Definitions) -> str | None:
    """番号 `numbers` とスナップショット `kept` が今の定義 `now` に合わない理由。合えば None。"""
    found = missing_bump(numbers, kept, now)
    if found is None and kept != {"writes": numbers["writes"], "definitions": now}:
        return f"スナップショットが古い。{Path(__file__).name} をスクリプトとして実行してスナップショットを作り直す"
    return found


def _numbers() -> dict[str, Any]:
    return json.loads(NUMBERS.read_text(encoding="utf-8"))


def _kept() -> dict[str, Any]:
    return json.loads(KEPT.read_text(encoding="utf-8"))


def _current() -> dict[str, Any]:
    """今の定義から作ったスナップショット（スナップショットのファイルが古くても、判定のテストを落とさない）。"""
    return {"writes": _numbers()["writes"], "definitions": definitions()}


def test_record_format_matches_the_definitions() -> None:
    assert problem(_numbers(), _kept(), definitions()) is None


def test_numbers_are_plain_integers_readable_without_ndf() -> None:
    numbers = _numbers()
    assert all(type(n) is int for n in (numbers["writes"], numbers["reads"]["from"], numbers["reads"]["to"]))


def _without(name: str) -> Callable[[Definitions], Definitions]:
    return lambda now: {k: v for k, v in now.items() if k != name}


@pytest.mark.parametrize(
    "change",
    [
        lambda now: {**now, "番号/チェックアウトの保存先": -1},
        lambda now: {**now, "ndf run の記録/times": "dict"},
        _without("計画のリポジトリ/queue"),
    ],
    ids=["形の番号", "項目の型", "項目を消す"],
)
def test_changed_definition_needs_a_higher_number(change: Callable[[Definitions], Definitions]) -> None:
    numbers, kept, now = _numbers(), _current(), change(definitions())
    assert "writes と reads.to を 1 つ上げて" in str(problem(numbers, kept, now))
    up = numbers["writes"] + 1
    raised = {"writes": up, "reads": {**numbers["reads"], "to": up}}
    assert "スナップショットを作り直す" in str(problem(raised, kept, now))  # 番号だけを上げても、スナップショットを作り直すまで通らない
    assert problem(raised, {"writes": up, "definitions": now}, now) is None


def test_changed_schema_needs_a_higher_number_but_wording_does_not(tmp_path: Path) -> None:
    for path in SCHEMAS.glob("*.json"):
        (tmp_path / path.name).write_bytes(path.read_bytes())
    target = tmp_path / "usage.schema.json"
    schema = json.loads(target.read_text(encoding="utf-8"))
    target.write_text(json.dumps({**schema, "description": "言い換えた説明"}), encoding="utf-8")
    assert problem(_numbers(), _current(), definitions(tmp_path)) is None
    changed = copy.deepcopy(schema)
    changed["properties"].popitem()
    target.write_text(json.dumps(changed), encoding="utf-8")
    assert "スキーマ/usage.schema.json" in str(problem(_numbers(), _current(), definitions(tmp_path)))


def test_added_definition_needs_only_the_kept_copy() -> None:
    now = {**definitions(), "計画/新しい項目": "list"}
    found = problem(_numbers(), _current(), now)
    assert found is not None and "1 つ上げて" not in found
    assert problem(_numbers(), {**_current(), "definitions": now}, now) is None


def test_reads_must_include_what_is_written() -> None:
    numbers = {"writes": 2, "reads": {"from": 1, "to": 1}}
    assert "範囲" in str(problem(numbers, _current(), definitions()))


def _rewrite() -> int:
    """スナップショットを作り直す。番号の上げ忘れがあれば、作り直さずに理由を出して 1 を返す。"""
    numbers, now = _numbers(), definitions()
    found = missing_bump(numbers, _kept(), now) if KEPT.exists() else None
    if found is not None:
        print(found, file=sys.stderr)
        return 1
    made = {"writes": numbers["writes"], "definitions": now}
    KEPT.write_text(json.dumps(made, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(_rewrite())
