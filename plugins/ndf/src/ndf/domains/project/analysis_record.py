"""解析の記録（`.ndf/analysis/project.json`）の形と、設定（`.ndf/project.json`）から旧い形のキーを取り除く処理（#4516）。

記録は、判定（`check.judge`）が読む値だけを持つ: 形のバージョン・解析器のバージョン・入力のファイルのハッシュ・ブランチの構成・
記録に対応する設定の指紋（`written_digest`）・書き出しの途中のマーカー（`pending`）。記録のディレクトリは中に置いた `.gitignore` で
git から外す。旧い形のキーは、`analysis` の `written` 以外・`test_duration`・読み手の無い 5 項目（`UNREAD_ITEMS`。#4521）・
`ci.workflows`・`ci.provider` である。課題の保存先の設定（`issues`）は、cross-review が残した指摘を起票するかを決めるのに読む
（`crossreview.leftover.primary_of`。#3780）ので、解析は書かないが取り除かず、人の書いた値を残す。旧版の解析が書いて人が直していない
`issues`（値が `analysis.written.issues` の指紋と合う）は、起票を有効にする操作ではないので旧い形のキーに数え、取り除く。
起票を有効にするには、利用者が `issues.primary` を書き直す。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.domains.project.items import obj, value_digest
from ndf.domains.records import files, jsonfile

# 解析の記録の形のバージョン
RECORD_VERSION = 1
# 記録のディレクトリを git から外す `.gitignore` の中身
IGNORE_TEXT = "# NDF の解析が書く記録。コミットしない\n*\n"
SCHEMA = contracts.schema_path("internal/project-analysis")
# 項目の中の旧い形のキー（`<項目>.<キー>`）
_OLD_IN_ITEMS = ("ci.workflows", "ci.provider")
# 読み手が無いので解析が書くのをやめた項目（#4521）。`issues` は cross-review の起票が読むので含めない（#3780）
UNREAD_ITEMS = ("languages", "services", "checks", "ndf_policies", "instructions")
# 項目ごと消す旧い形のキー
OLD_ITEMS = ("test_duration", *UNREAD_ITEMS)


def analysis_wrote(doc: Optional[dict[str, Any]], key: str) -> bool:
    """設定の項目 `key` の値が、前の `write` が書いたまま（`analysis.written` の指紋と合う）か。"""
    digest = written_digests(doc).get(key)
    return isinstance(doc, dict) and key in doc and isinstance(digest, str) and digest == value_digest(doc[key])


def old_items(doc: Optional[dict[str, Any]]) -> tuple[str, ...]:
    """`doc` から項目ごと消す旧い形のキー。旧版の解析が書いたままの `issues` を含める。"""
    # 課題の保存先は、旧版の解析が書いたままのときだけ旧い形に数える（人が直した値は残す。#3780）
    return (*OLD_ITEMS, "issues") if analysis_wrote(doc, "issues") else OLD_ITEMS


def strip_item(key: str, value: Any) -> tuple[Any, list[str]]:
    """設定の 1 項目の値から旧い形のキーを取り除いた値と、取り除いたキーの名前。入力を書き換えない。"""
    if isinstance(value, dict):
        found = [k for k in value if f"{key}.{k}" in _OLD_IN_ITEMS]
        if found:
            return {k: v for k, v in value.items() if k not in found}, [f"{key}.{k}" for k in found]
    return value, []


def strip_legacy(doc: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """設定から旧い形のキーを取り除いたコピーと、見つけたキーの名前（設定のキーの順）。入力を書き換えない。"""
    out: dict[str, Any] = {}
    names: list[str] = []
    old = old_items(doc)
    for key, value in doc.items():
        if key in old:
            names.append(key)
        elif key == "analysis" and isinstance(value, dict):
            names += [f"analysis.{k}" for k in value if k != "written"]
            out[key] = {"written": value["written"]} if "written" in value else {}
        else:
            out[key], found = strip_item(key, value)
            names += found
    return out, names


def load(main: Path) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """メインディレクトリの解析の記録。(記録, None) か、無い・読めない・形が違うときは (None, 理由)。"""
    path = files.path(main, "project-analysis")
    if not path.is_file():
        return None, "解析の記録が無い"
    try:
        record = jsonfile.read_object(path)
    except jsonfile.JsonFileError as exc:
        return None, f"解析の記録が読めない: {exc}"
    except UnicodeDecodeError as exc:
        return None, f"解析の記録が読めない: UTF-8 として読めない（位置 {exc.start}）"
    errs = contracts.schema_errors(record, SCHEMA)
    if errs:
        return None, f"解析の記録が形に合わない: {'; '.join(errs[:3])}"
    return record, None


def written_digests(doc: Optional[dict[str, Any]]) -> dict[str, Any]:
    """前の `write` が書いた値の指紋（設定の `analysis.written`）。無ければ空。"""
    return obj(obj(obj(doc).get("analysis")).get("written"))


def written_digest(doc: Optional[dict[str, Any]]) -> str:
    """記録に対応する設定の指紋: 設定の書いた値の指紋（`analysis.written`。無ければ `{}`）の指紋。"""
    return value_digest(written_digests(doc))
