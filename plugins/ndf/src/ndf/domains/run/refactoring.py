"""リファクタリングの Issue の見分け・工程の指示に足す材料・指標の表（#6102）。

どの Issue でも読ませる Skill の文書は `skill_files` が渡す。ここは、Skill `refactoring` の references と `cross-refactoring` のテンプレートのパスを、リファクタリングの Issue の指示へ渡して読ませる。
文は写さない。観点と兆候の名前は `vocabulary.md` の表から読む。

リファクタリングの Issue は題の頭（`TITLE_HEAD`）で見分け、工程の定義の `refactoring` の値を工程の値へ重ねる（`step_for`）。
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts, identity
from ndf.adapters.git import Git
from ndf.core import mdtable
from ndf.domains.run import codemetrics
from ndf.domains.run.codemetrics import Snapshot
from ndf.domains.run.flow import definition_file

TITLE_HEAD = "リファクタリング:"
# リファクタリングの PR の本文の、指標の見出し。次の測定が、不具合の原因の PR がリファクタリングかを見分ける
PR_HEAD = "## リファクタリングの指標"
REFERENCES = "skills/refactoring/references"
PROMPTS = "skills/cross-refactoring/prompts"
VOCABULARY = f"{REFERENCES}/vocabulary.md"
# 起票の本文に載せる兆候（`vocabulary.md` の識別子）
SMELLS = ("dead_code", "duplication", "scattered_config", "conditional_chain", "deep_nesting", "long_method")
_VIEWPOINT = re.compile(r"^\| `\w+` \| ([^|]+?) — ", re.MULTILINE)
_NAME = re.compile(r"^\| `(\w+)` \| ([^|]+?) \|$", re.MULTILINE)
NOT_MEASURED = "—"
# 複雑度の上限の、設定 `debt` のキー
MAX_COMPLEXITY = "max_complexity"


def is_refactoring(title: str) -> bool:
    """Issue の題 `title` がリファクタリングの Issue のものか（全角のコロンも認める）。"""
    return title.strip().replace("：", ":").startswith(TITLE_HEAD)


def step_for(step: Mapping[str, Any], title: str, tree: Path) -> tuple[Mapping[str, Any], dict[str, str]]:
    """Issue の題 `title` に合わせた工程の定義と、工程の指示へ足す値。リファクタリングの Issue なら `refactoring` の値を重ねる。"""
    if "refactoring" not in step or not is_refactoring(title):
        return step, {}
    adapted, paths = {**step, **step["refactoring"]}, paths_for(tree)
    if "rules_file" in adapted:
        adapted["rules"] = contracts.load_text(definition_file(adapted["rules_file"])).rstrip("\n").format(**paths)
    return adapted, paths


def viewpoints() -> list[str]:
    """観点の名前（`vocabulary.md` の順）。"""
    return _VIEWPOINT.findall(_read_names())


def smells() -> list[str]:
    """起票の本文に載せる兆候の名前。"""
    names = dict(_NAME.findall(_read_names()))
    return [names[s] for s in SMELLS]


def _read_names() -> str:
    return (identity.load().root / VOCABULARY).read_text(encoding="utf-8")


def paths_for(tree: Path) -> dict[str, str]:
    """工程の指示へ渡す、読ませる文書のパス。言語ごとの注意は、作業場所 `tree` にあるファイルの言語のものだけ。"""
    root = identity.load().root
    files = Git(tree).run("ls-files", "-z").split("\0")
    found = sorted({language for f in files if f and (language := codemetrics.language_of(f))})
    notes = [p for language in found if (p := root / REFERENCES / f"lang-{language}.md").is_file()]
    listed = "\n".join(f"- {p}" for p in notes) or "- この言語の注意は無い"
    return {"references": str(root / REFERENCES), "templates": str(root / PROMPTS), "language_notes": listed}


class _Metric(NamedTuple):
    """表の 1 行。`value` は、範囲に入るパスか（`inside`）を受けて値を返す。"""

    id: str  # 測れなかった理由（`Gap.metric`）の名前。必ず測れるものは空
    label: str
    value: Callable[[Snapshot, Callable[[str], bool]], int]
    bound: str = ""  # この設定（`debt`）の上限までは、触った範囲で増えても悪くしたと数えない。空なら増えたら数える


def _touching(rows: Iterable[Collection[str]], inside: Callable[[str], bool]) -> int:
    return sum(1 for paths in rows if any(map(inside, paths)))


def _metric_rows(over: int) -> list[_Metric]:
    return [
        _Metric("complexity", f"複雑度 {over} 超の関数の数", lambda s, at: sum(1 for f in s.complex_functions(over) if at(f.path))),
        _Metric(
            "complexity", "最大の複雑度", lambda s, at: max((f.complexity for f in s.functions if at(f.path)), default=0), MAX_COMPLEXITY
        ),
        _Metric("", "重複の塊の数", lambda s, at: _touching(s.blocks, at)),
        _Metric("clones", "jscpd の重複の箇所の数", lambda s, at: _touching(([p for p, _, _ in c.places] for c in s.clones), at)),
        _Metric("copies", "copy-dup の件数", lambda s, at: _touching((c.paths for c in s.copies), at)),
        _Metric(
            "complexity",
            "最長の関数の行数",
            lambda s, at: max((f.lines for f in s.functions if at(f.path)), default=0),
            "max_function_lines",
        ),
        _Metric("", "最大のファイルの行数", lambda s, at: max((n for p, n in s.files.items() if at(p)), default=0), "max_file_lines"),
        _Metric("unused", "使われない関数・import の件数", lambda s, at: _touching((u.paths for u in s.unused), at)),
        _Metric("cyclic", "import の循環に入るファイルの数", lambda s, at: sum(map(at, s.cyclic))),
    ]


def _cell(found: Snapshot, metric: _Metric, touched: Optional[Collection[str]]) -> str:
    """表の 1 マス。範囲の言語のどれも測れなければ `NOT_MEASURED`。"""

    def inside(path: str) -> bool:
        return touched is None or path in touched

    languages = {codemetrics.language_of(p) for p in found.files if inside(p)}
    if languages and languages <= {language for language, _ in found.gaps_of(metric.id)}:
        return NOT_MEASURED
    return str(metric.value(found, inside))


def worsened(before: Snapshot, after: Snapshot, debt: Mapping[str, Any], touched: Collection[str]) -> list[str]:
    """触った範囲 `touched` で悪くした指標と前後の値。前後のどちらかを測れなかった指標は比べない（#6153）。"""
    found = []
    for metric in _metric_rows(debt[MAX_COMPLEXITY]):
        old, new = (_cell(s, metric, touched) for s in (before, after))
        if NOT_MEASURED not in (old, new) and int(new) > max(int(old), debt[metric.bound] if metric.bound else 0):
            found.append(f"{metric.label} {old} → {new}")
    return found


def table(before: Snapshot, after: Snapshot, debt: Mapping[str, Any], touched: Optional[Collection[str]] = None) -> str:
    """指標の前後の表と、測れなかった指標の理由。`touched` があれば、触った範囲の列も並べる。"""
    scopes = [("全体", None)] if touched is None else [("触った範囲", touched), ("全体", None)]
    metrics = _metric_rows(debt[MAX_COMPLEXITY])
    header = ["指標", *(f"{name}の{when}" for name, _ in scopes for when in ("前", "後"))]
    rows = [[m.label, *(_cell(s, m, paths) for _, paths in scopes for s in (before, after))] for m in metrics]
    labels = {m.id: m.label for m in reversed(metrics)}
    gaps: dict[tuple[str, str], set[str]] = defaultdict(set)
    for gap in (*before.gaps, *after.gaps):
        gaps[labels[gap.metric], gap.reason].add(gap.language)
    notes = [f"- {label}（{'・'.join(sorted(languages))}）: {reason}" for (label, reason), languages in gaps.items()]
    return "\n".join([*mdtable.table(header, rows), *(["", "測れなかった指標と理由:", "", *notes] if notes else [])])
