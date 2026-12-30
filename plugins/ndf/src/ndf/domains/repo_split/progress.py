"""分離の進みの記録（#7704）: 親の Issue の本文の章 `HEADING` を読み、組み立てる。通信はしない。

書くのは `ndf repo-split` だけである。今の段は書かない（章と事実から毎回求める）。人への頼みと承認の状態も書かない。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import NamedTuple, Optional

from ndf.core import issue_body, mdtable
from ndf.domains.repo_split.stages import Stage, Table

HEADING = "## リポジトリの分離の進み"
_TARGET, _PATHS, _WAY, _UNDONE = "移す先", "移すパス", "移し方", "外した記録"
_UNDECIDED = "未定"
_WITH_HISTORY, _FILES_ONLY = "履歴ごと", "今のファイルだけ"
_WAYS = {_WITH_HISTORY: False, _FILES_ONLY: True}
_HEAD = ("条件", "満たした日", "証拠")
_FIELD = re.compile(r"^- ([^:]+): (.+)$")
_SKIPPED = re.compile(r"段 (\d+)")
# 逃がしていない縦線（セルの区切り）
_BAR = re.compile(r"(?<!\\)\|")


class Unreadable(Exception):
    """章の形が違う。"""


class Entry(NamedTuple):
    """記録の 1 行。満たした日と、証拠（飛ばした段なら理由）。"""

    on: str
    evidence: str


@dataclass(frozen=True)
class Progress:
    """章の中身。`target` は未定なら None、`undone` は外した記録の行。"""

    target: Optional[str]
    paths: tuple[str, ...]
    files_only: bool = False
    done: dict[str, Entry] = field(default_factory=dict)
    skipped: dict[int, Entry] = field(default_factory=dict)
    undone: tuple[str, ...] = ()

    def finish(self, condition: str, stage: Stage, entry: Entry) -> Progress:
        """条件を満たした。証拠が同じなら変えない。段を飛ばした記録があれば外す。"""
        kept = self.done.get(condition)
        if kept is not None and kept.evidence == entry.evidence:
            return self
        skipped = {n: e for n, e in self.skipped.items() if n != stage.id}
        return replace(self, done={**self.done, condition: entry}, skipped=skipped)

    def skip(self, stage: Stage, entry: Entry) -> Progress:
        """段を飛ばした。理由が同じなら変えない。"""
        kept = self.skipped.get(stage.id)
        if kept is not None and kept.evidence == entry.evidence:
            return self
        return replace(self, skipped={**self.skipped, stage.id: entry})

    def undo(self, condition: str, stage: Stage, table: Table, entry: Entry) -> Progress:
        """条件の記録と、その段を先に終えないと始められない段の記録を外す。外す記録が無ければ変えない。"""
        later = table.after(stage)
        gone = {condition} | {c.id for s in table.stages if s.id in later for c in s.conditions}
        done = {c: e for c, e in self.done.items() if c not in gone}
        skipped = {n: e for n, e in self.skipped.items() if n not in later}
        if (done, skipped) == (self.done, self.skipped):
            return self
        return replace(self, done=done, skipped=skipped, undone=(*self.undone, f"{condition}（{entry.on}）{entry.evidence}"))


def _cells(line: str) -> list[str]:
    return [cell.strip().replace("\\|", "|") for cell in _BAR.split(line.strip())[1:-1]]


def _row_into(cells: list[str], table: Table, done: dict[str, Entry], skipped: dict[int, Entry]) -> None:
    if len(cells) != len(_HEAD):
        raise Unreadable(f"記録の行の列の数が違う: {cells}")
    name, entry = cells[0], Entry(cells[1], cells[2])
    found = _SKIPPED.fullmatch(name)
    stage = None if found is None else table.stage(int(found[1]))
    if stage is not None and stage.skippable:
        skipped[stage.id] = entry
    elif table.stage_of(name) is not None:
        done[name] = entry
    else:
        raise Unreadable(f"段の表に無い条件か、飛ばせない段: {name}")


def chapter_of(body: Optional[str]) -> Optional[str]:
    """本文の章の中身。無ければ None。書く前に、読んだ時から変わっていないかを比べるのにも使う。"""
    return issue_body.section_text(body, HEADING)


def parse(section: str, table: Table) -> Progress:
    """章の中身 `section` を読む。形が違えば `Unreadable`。"""
    lines = section.splitlines()
    pairs = [(m[1], m[2].strip()) for m in map(_FIELD.match, lines) if m is not None]
    fields = dict(pairs)
    paths = tuple(re.findall(r"`([^`]+)`", fields.get(_PATHS, "")))  # noqa: NDF502 ファイル: 行の無い章は、すぐ下で断る
    if _TARGET not in fields or not paths or fields.get(_WAY) not in _WAYS:
        raise Unreadable(f"「{_TARGET}」「{_PATHS}」「{_WAY}」の行がそろわない")
    done: dict[str, Entry] = {}
    skipped: dict[int, Entry] = {}
    rows = [_cells(line) for line in lines if line.startswith("|")]
    for cells in rows[2:]:  # 見出しと区切りの行を除く
        _row_into(cells, table, done, skipped)
    target = None if fields[_TARGET] == _UNDECIDED else fields[_TARGET]
    return Progress(target, paths, _WAYS[fields[_WAY]], done, skipped, tuple(text for name, text in pairs if name == _UNDONE))


def render(progress: Progress, table: Table) -> str:
    """章（見出しを含む。末尾は改行）。行は段の表の順に並べる。"""
    named: list[tuple[str, Optional[Entry]]] = []
    for stage in table.stages:
        named += [(c.id, progress.done.get(c.id)) for c in stage.conditions]
        named.append((f"段 {stage.id}", progress.skipped.get(stage.id)))
    rows = [[name, entry.on, entry.evidence.replace("|", "\\|")] for name, entry in named if entry is not None]
    lines = [
        HEADING,
        "",
        f"- {_TARGET}: {_UNDECIDED if progress.target is None else progress.target}",
        f"- {_PATHS}: {'・'.join(f'`{p}`' for p in progress.paths)}",
        f"- {_WAY}: {_FILES_ONLY if progress.files_only else _WITH_HISTORY}",
        *(f"- {_UNDONE}: {text}" for text in progress.undone),
        "",
        *mdtable.table(_HEAD, rows),
    ]
    return "\n".join(lines) + "\n"
