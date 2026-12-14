"""文書の断片から文書を組み立てる口（`ndf records docs build`・`split`。#6088）。

断片は `docs/<対象>/fragments/<文書のパス>/` に置き、組み立てた文書は `docs/<対象>/<文書のパス>.md` に書く（追跡しない）。
網羅の決まりは `docs/<対象>/fragments/coverage.json` に置く。決まりの名前ごとに、その文書の断片のどれかが先頭の行に
名前を持たなければ、断片の無いものとして知らせる。

    {"rules": [{"what": "工程", "chapter": "detail/run",
                "from": {"files": "flows/*.json", "ids": "steps"}},
               {"what": "モジュール", "chapter": "detail/run", "from": {"files": "src/app/run/*.py", "except": ["__init__.py"]}}]}

`from.ids` があれば、合う JSON のファイルのその配列の項目の `id` が名前、無ければ合うファイルの名前が名前である。`from.except` の名前は除く。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ndf.domains.records import doc_parts_decide as dp

ROOT = "docs"
PARTS = "fragments"
COVERAGE = "coverage.json"


def parts_dirs(root: Path) -> list[Path]:
    """断片を置く対象（`docs/<対象>/fragments/`）。"""
    return sorted(p for p in (root / ROOT).glob(f"*/{PARTS}") if p.is_dir())


def documents(parts: Path) -> dict[str, list[Path]]:
    """文書のパス（`parts/` からの相対。拡張子なし）→ 並べた断片。断片を直に持つディレクトリが 1 つの文書である。"""
    out: dict[str, list[Path]] = {}
    for d in sorted({f.parent for f in parts.rglob("*.md")} - {parts}):
        files = {f.name: f for f in d.iterdir() if f.is_file() and f.suffix == ".md"}
        out[d.relative_to(parts).as_posix()] = [files[n] for n in dp.ordered(files)]
    return out


def chapter_head(chapter: Path) -> str:
    """文書の断片のうち先頭の 1 つの本文（frontmatter を読むため）。断片が無ければ空。"""
    names = dp.ordered(f.name for f in chapter.iterdir() if f.is_file() and f.suffix == ".md") if chapter.is_dir() else []
    return (chapter / names[0]).read_text(encoding="utf-8") if names else ""


def _part_texts(parts: Path) -> dict[str, list[str]]:
    return {doc: [f.read_text(encoding="utf-8") for f in files] for doc, files in documents(parts).items()}


def _rule_names(root: Path, source: Any) -> tuple[str, ...]:
    if not isinstance(source, dict) or not isinstance(source.get("files"), str):
        raise dp.PartsError("網羅の決まりの from に files が無い")
    found: list[str] = []
    for f in sorted(root.glob(source["files"])):
        if "ids" not in source:
            found.append(f.name)
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        items = data[source["ids"]] if isinstance(data, dict) and isinstance(data.get(source["ids"]), list) else ()
        found += [i["id"] for i in items if isinstance(i, dict) and isinstance(i.get("id"), str)]
    skip = set(source["except"]) if "except" in source else set()
    return tuple(n for n in dict.fromkeys(found) if n not in skip)


def coverage_rules(root: Path, parts: Path) -> list[dp.Rule]:
    path = parts / COVERAGE
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise dp.PartsError(f"{path.relative_to(root)} を読めない: {exc}") from exc
    rows = raw.get("rules") if isinstance(raw, dict) else None
    if not isinstance(rows, list):
        raise dp.PartsError(f"{path.relative_to(root)} に rules の配列が無い")
    return [dp.Rule(str(r["what"]), str(r["chapter"]), _rule_names(root, r.get("from"))) for r in rows]


def uncovered(root: Path) -> list[dict[str, str]]:
    """断片の無いモジュール・工程など（網羅の決まりの名前）。"""
    out: list[dict[str, str]] = []
    for parts in parts_dirs(root):
        texts = _part_texts(parts)
        for rule in coverage_rules(root, parts):
            where = (parts / rule.chapter).relative_to(root).as_posix()
            out += [{"path": where, "term": name, "reason": f"{rule.what}の断片が無い"} for name in dp.uncovered_names(rule, texts)]
    return out


def build_docs(root: Path, check: bool) -> list[dict[str, str]]:
    """断片から文書を組み立てる。`check` なら書かない。組み立てた（`check` なら組み立てられる）文書を返す。"""
    built: list[dict[str, str]] = []
    for parts in parts_dirs(root):
        for doc, texts in _part_texts(parts).items():
            target = parts.parent / f"{doc}.md"
            if not check:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(dp.join_parts(texts), encoding="utf-8")
            built.append({"path": target.relative_to(root).as_posix()})
    return built


def split_doc(root: Path, document: str) -> list[dict[str, str]]:
    """組み立てた文書 1 本（`docs/<対象>/<文書のパス>.md`）を断片へ分けて、元の文書を消す。書いた断片を返す。"""
    source = root / document
    rel = Path(document)
    if len(rel.parts) < 3 or rel.parts[0] != ROOT or rel.suffix != ".md" or not source.is_file():
        raise dp.PartsError(f"docs/<対象>/<文書のパス>.md の文書でない: {document}")
    folder = root / ROOT / rel.parts[1] / PARTS / Path(*rel.parts[2:]).with_suffix("")
    if folder.exists():
        raise dp.PartsError(f"断片が既にある: {folder.relative_to(root)}")
    pieces = dp.split_parts(source.read_text(encoding="utf-8"))
    folder.mkdir(parents=True)
    written = []
    for name, text in zip(dp.part_names(len(pieces)), pieces):
        (folder / name).write_text(text, encoding="utf-8")
        written.append({"path": (folder / name).relative_to(root).as_posix()})
    source.unlink()
    return written
