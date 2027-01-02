"""文書の断片から文書を組み立てる口（`ndf records docs build`・`split`。#6088）。

断片は `docs/<対象>/fragments/<文書のパス>/` に置き、組み立てた文書（まとめの文書）は `docs/<対象>/<文書のパス>.md` に書く。
まとめの文書の置き方は設定（`.ndf/project.json` の `workflow.assembled_docs`。用語集の文書も同じ）で選ぶ（#6835）。
`untracked`（既定）はまとめの文書を追跡しない。`release` はまとめの文書を追跡し、版上げの PR だけが組み立てて入れる。ふだんの PR は断片だけを変える。
網羅の決まりは `docs/<対象>/fragments/coverage.json` に置く。決まりの名前ごとに、その文書の断片のどれかが先頭の行に
名前を持たなければ、断片の無いものとして知らせる。

    {"rules": [{"what": "工程", "chapter": "detail/run",
                "from": {"files": "flows/*.json", "ids": "steps"}},
               {"what": "モジュール", "chapter": "detail/run", "from": {"files": "src/app/run/*.py", "except": ["__init__.py"]}}]}

`from.ids` があれば、合う JSON のファイルのその配列の項目の `id` が名前、無ければ合うファイルの名前が名前である。`from.except` の名前は除く。
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.core import json_pointer
from ndf.domains.records import doc_parts_decide as dp
from ndf.domains.records import files, jsonfile

ROOT = "docs"
PARTS = "fragments"
COVERAGE = "coverage.json"
# 断片のパス（根からの相対）。1 つ目が対象、2 つ目が文書のパス
_PART = re.compile(rf"{ROOT}/([^/]+)/{PARTS}/(.+)/[^/]+\.md", re.DOTALL)
# まとめの文書の置き方の設定の位置と値（版上げで組み立てる・追跡しない）
SETTING = "/workflow/assembled_docs"
RELEASE, UNTRACKED = "release", "untracked"


def assembled_mode(root: Path) -> str:
    """まとめの文書の置き方（`RELEASE` か `UNTRACKED`）。設定が無ければ `UNTRACKED`、読めなければ `PartsError`。"""
    path = files.path(root, "project")
    if not path.is_file():
        return UNTRACKED
    try:
        project = jsonfile.read_object(path)
    except jsonfile.JsonFileError as exc:
        raise dp.PartsError(str(exc)) from exc
    return mode_in(project)


def mode_in(project: Mapping[str, Any]) -> str:
    """読んだ `.ndf/project.json` の中身 `project` の、まとめの文書の置き方。値が違えば `PartsError`。"""
    value = json_pointer.value_of(project, SETTING, UNTRACKED)
    if value not in (RELEASE, UNTRACKED):
        raise dp.PartsError(f"{SETTING} は {RELEASE} か {UNTRACKED}: {value!r}")
    return str(value)


def parts_dirs(root: Path) -> list[Path]:
    """断片を置く対象（`docs/<対象>/fragments/`）。"""
    return sorted(p for p in (root / ROOT).glob(f"*/{PARTS}") if p.is_dir())


def document_of(part: str) -> Optional[str]:
    """断片のパス（根からの相対）→ その断片から組み立てる文書のパス。断片を直に持つディレクトリが 1 つの文書である。断片でなければ None。"""
    m = _PART.fullmatch(part)
    return None if m is None else f"{ROOT}/{m[1]}/{m[2]}.md"


def documents(parts: Path) -> dict[str, list[Path]]:
    """文書のパス（`parts/` からの相対。拡張子なし）→ 並べた断片。どれが断片かは `document_of` が決める。"""
    root, out = parts.parents[2], {}
    for d in sorted({f.parent for f in parts.rglob("*.md") if document_of(f.relative_to(root).as_posix()) is not None}):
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


def build_docs(root: Path, check: bool, into: Optional[Path] = None) -> list[dict[str, str]]:
    """断片から文書を組み立てる。`check` なら書かない。組み立てた（`check` なら組み立てられる）文書を返す。

    `into` があれば、根の代わりにその下の同じ相対パスへ書く（読むための写し）。"""
    built: list[dict[str, str]] = []
    for parts in parts_dirs(root):
        for doc, texts in _part_texts(parts).items():
            rel = (parts.parent / f"{doc}.md").relative_to(root)
            if not check:
                target = (into or root) / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(dp.join_parts(texts), encoding="utf-8")
            built.append({"path": rel.as_posix()})
    return built


def split_doc(root: Path, document: str) -> list[dict[str, str]]:
    """組み立てた文書 1 本（`docs/<対象>/<文書のパス>.md`）を断片へ分ける。書いた断片を返す。

    まとめの文書を追跡しない設定では元の文書を消し、版上げで組み立てる設定では残す（中身は組み立て直した文書と同じ）。
    組み立て直して元に戻らない文書は分けずに `PartsError`（理由を添える）。"""
    source = root / document
    folder = fragments_of(root, document)
    if not source.is_file():
        raise dp.PartsError(f"docs/<対象>/<文書のパス>.md の文書でない: {document}")
    if folder.exists():
        raise dp.PartsError(f"断片が既にある: {folder.relative_to(root)}")
    text = source.read_text(encoding="utf-8")
    gap = dp.roundtrip_gap(text)
    if gap is not None:
        raise dp.PartsError(f"{document} は分けない: {gap}")
    pieces = dp.split_parts(text)
    folder.mkdir(parents=True)
    written = []
    for name, text in zip(dp.part_names(len(pieces)), pieces):
        (folder / name).write_text(text, encoding="utf-8")
        written.append({"path": (folder / name).relative_to(root).as_posix()})
    if assembled_mode(root) == UNTRACKED:
        source.unlink()
    return written


def fragments_of(root: Path, document: str) -> Path:
    """まとめの文書（`docs/<対象>/<文書のパス>.md`）の断片のディレクトリ。まとめの文書の形でなければ `PartsError`。"""
    rel = Path(document)
    if len(rel.parts) < 3 or rel.parts[0] != ROOT or rel.suffix != ".md":
        raise dp.PartsError(f"docs/<対象>/<文書のパス>.md の文書でない: {document}")
    return root / ROOT / rel.parts[1] / PARTS / Path(*rel.parts[2:]).with_suffix("")


def carry_doc(root: Path, document: str, old: str, new: str) -> list[str]:
    """まとめの文書 `document` を `old` から `new` へ変えた変更を、今の断片へ移して書く。移せなかった変更の説明を返す。"""
    folder = fragments_of(root, document)
    if not folder.is_dir():
        return [f"{document}: 断片が無い"]
    names = dp.ordered(f.name for f in folder.iterdir() if f.is_file() and f.suffix == ".md")
    done = dp.carry_parts(old, new, [(n, (folder / n).read_text(encoding="utf-8")) for n in names])
    for name in done.removes:
        (folder / name).unlink()
    for name, text in done.writes.items():
        (folder / name).write_text(text, encoding="utf-8")
    return [f"{document}: {why}" for why in done.left]
