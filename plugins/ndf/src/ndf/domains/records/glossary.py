"""用語集の文書を書く口（`render`・`render --check`）と、意味の説明・出所の検査の口（N8a・#1616・fix:3190・#5780）。

保存先は用語集の設定（表 ndf-files の glossary の行）から読む。設定の `document` は索引のパス、`document_dir` は
コンテキストごとのファイルの保存先、`max_lines` は 1 ファイルの上限の行数。無ければ既定を使う。

設定に `terms_dir` があれば、SSOT の `terms` の後に、そのディレクトリの語の断片（`*.json`。1 語 1 ファイル）を名前の順に足して読む。
並行する Issue が同じファイルの末尾へ語を足して衝突しないようにするため（#6088）。

生成した文書を追跡しないリポジトリ（git が無視するパスに置く。#6088）では、`render --check` はその文書を照らさず、
上限の行数に収まるかだけを見る。追跡しない文書は CI が作り直すので、手元の写しの古さで落とさない。
まとめの文書を版上げで組み立てる設定（`doc_parts.SETTING` が `release`。#6835）でも、文書の古さでは落とさない。版上げの PR だけが作り直して入れる。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.contracts import limits
from ndf.domains.records import doc_parts, files, jsonfile
from ndf.domains.records import glossary_decide as gd

# 設定に max_lines が無いときの 1 ファイルの上限の行数の方針（contracts/limits/）
MAX_LINES = "glossary.max-lines"


class GlossaryError(ValueError):
    """設定か SSOT が読めない。"""


def _read_json(path: Path) -> Any:
    try:
        return jsonfile.read(path)
    except jsonfile.JsonFileError as exc:
        raise GlossaryError(str(exc)) from exc


def settings_file(root: Path) -> Path:
    """用語集の設定のファイル（`.ndf/glossary.json`。無いこともある）。"""
    return files.path(root, "glossary")


def layout(root: Path) -> gd.Layout:
    """設定から保存先を求める。設定が無い・source か document が無ければ `GlossaryError`。"""
    return layout_from_settings(_read_json(settings_file(root)))


def layout_from_settings(raw: Any) -> gd.Layout:
    """解析済みの設定から保存先を求める。source か document が無ければ `GlossaryError`。"""
    if not isinstance(raw, dict) or not isinstance(raw.get("source"), str) or not isinstance(raw.get("document"), str):
        raise GlossaryError("用語集の設定に source と document が無い")
    document = raw["document"]
    # document_dir が無ければ索引のパスから拡張子を除いたディレクトリ
    default_dir = str(Path(document).with_suffix(""))
    document_dir = raw["document_dir"] if isinstance(raw.get("document_dir"), str) else default_dir
    max_lines = raw["max_lines"] if isinstance(raw.get("max_lines"), int) else int(limits.value(MAX_LINES, "count"))
    terms_dir = raw["terms_dir"] if isinstance(raw.get("terms_dir"), str) else ""
    return gd.Layout(raw["source"], document, document_dir, max_lines, terms_dir)


def load(root: Path, lay: gd.Layout) -> dict[str, Any]:
    """SSOT と語の断片を読む。contexts と terms の配列が無い・断片が 1 つの語でない・語の context が contexts に無ければ `GlossaryError`。"""
    g = _read_json(root / lay.source)
    if not isinstance(g, dict) or not isinstance(g.get("contexts"), list) or not isinstance(g.get("terms"), list):
        raise GlossaryError(f"{lay.source} に contexts と terms の配列が無い")
    parts = [(f, _read_json(f)) for f in term_files(root, lay)]
    for f, term in parts:
        if not isinstance(term, dict) or not isinstance(term.get("term"), str) or not isinstance(term.get("context"), str):
            raise GlossaryError(f"{f} が 1 つの語（term と context を持つ object）でない")
    terms = [*g["terms"], *(term for _, term in parts)]
    known = {c.get("id") for c in g["contexts"] if isinstance(c, dict)}
    unknown = sorted({f"{t.get('term')}（{t.get('context')}）" for t in terms if t.get("context") not in known})
    if unknown:
        raise GlossaryError(
            f"{lay.source} の contexts に無いコンテキストの語がある: {', '.join(unknown)}。使えるのは {', '.join(sorted(map(str, known)))}"
        )
    return {**g, "terms": terms}


def term_files(root: Path, lay: gd.Layout) -> list[Path]:
    """語の断片のファイル（名前の順）。`terms_dir` を使わなければ空。"""
    return sorted((root / lay.terms_dir).glob("*.json")) if lay.terms_dir else []


def save(root: Path, lay: gd.Layout, g: Mapping[str, Any]) -> list[str]:
    """`load` と同じ並びの語を持つ用語集を、SSOT と語の断片へ書き戻す。変わったファイルだけを書き、そのパスを返す。"""
    parts = term_files(root, lay)
    own = len(g["terms"]) - len(parts)
    rows = [(root / lay.source, {**g, "terms": g["terms"][:own]}), *zip(parts, g["terms"][own:])]
    changed = [(path, value) for path, value in rows if _read_json(path) != value]
    for path, value in changed:
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return [path.relative_to(root).as_posix() for path, _ in changed]


def _current(root: Path, paths: list[str]) -> dict[str, Optional[str]]:
    out: dict[str, Optional[str]] = {}
    for p in paths:
        f = root / p
        out[p] = f.read_text(encoding="utf-8") if f.is_file() else None
    return out


def git_ignored(root: Path, paths: list[str]) -> set[str]:
    """`paths` のうち git が無視するもの（追跡しない生成物）。git のリポジトリでなければ空。"""
    done = Git(root).attempt("check-ignore", "--", *paths) if paths else None
    return set(done.stdout.splitlines()) if done is not None and done.returncode == 0 else set()


def render(root: Path, check: bool) -> list[dict[str, str]]:
    """文書を作る。`check` なら書かずに、今と違うファイルを返す。書いたときは書いたファイルを返す。

    上限を超えるコンテキストがあれば `glossary_decide.RenderError`（ファイルを書かない）。
    """
    lay = layout(root)
    rendered = gd.render_files(load(root, lay), lay)
    differ = gd.stale(rendered, _current(root, sorted(rendered)))
    if check:
        ignored = set(differ) if doc_parts.assembled_mode(root) == doc_parts.RELEASE else git_ignored(root, differ)
        differ = [p for p in differ if p not in ignored]
    else:
        for p in differ:
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            (root / p).write_text(rendered[p], encoding="utf-8")
    return [{"path": p} for p in differ]


def documents_at(git: Git, commit: str) -> list[str]:
    """コミットの用語集の元データから作る文書のパス。設定が無いか、設定に元データか文書の保存先が無ければ空。"""
    setting = git.blobs(f"{commit}:{files.relpath('glossary')}")[0]
    raw = {} if setting is None else json.loads(setting)
    if "source" not in raw or "document" not in raw:
        return []
    lay = layout_from_settings(raw)
    source = git.blobs(f"{commit}:{lay.source}")[0]
    if source is None:
        raise GlossaryError(f"用語集の元データ {lay.source} が {commit} に無い")
    # 文書のパスはコンテキストだけで決まるので、語は読まない
    return list(gd.render_files({"contexts": json.loads(source)["contexts"], "terms": []}, lay))


def check_meanings(root: Path) -> list[dict[str, str]]:
    """意味の説明に残った廃止した語。"""
    lay = layout(root)
    return gd.deprecated_in_meanings(load(root, lay))


def check_sources(root: Path) -> list[dict[str, str]]:
    """出所が無いファイルを指す語。断片から組み立てる文書（追跡しない。`ndf records docs build`）はあるとみなす。"""
    built = {row["path"] for row in doc_parts.build_docs(root, check=True)}
    return gd.missing_sources(load(root, layout(root)), lambda path: path in built or (root / path).exists())
