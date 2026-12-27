"""引継ぎ文書を確かめる口・一覧する口と、テンプレートに無いセクションを退避する口（N8a・#1785・#1835・#6136）。

本文に書いたパスは、リポジトリの根からの相対パス（絶対パスはそのまま）で実在を確かめる。退避は退避先を先に
書き、書けてから本体を書き換える（退避先を書けなければ本体を変えない）。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits as limits_mod
from ndf.core import places
from ndf.domains.records import handoff_decide as hd

# 退避先（`<名>-history.md`）の名の末尾。一覧に出さない
HISTORY_SUFFIX = "-history.md"
# 終わった文書を移すディレクトリの名（保存先の直下）
DONE_DIR = hd.DONE


def memo_folder(root: Path) -> Path:
    """リポジトリの根 `root` の、引継ぎ文書の保存先。"""
    return root / places.relpath("ndf-handoff")


def body_limits() -> hd.Limits:
    """本体の上限（コントラクトの limits の handoff.lines・handoff.bytes）。"""
    return hd.Limits(int(limits_mod.value("handoff.lines", "count")), int(limits_mod.value("handoff.bytes", "count")))


def check_file(path: Path, root: Path, limits: hd.Limits) -> hd.CheckReport:
    """引継ぎ文書 1 本を確かめる。読めなければ `OSError`。"""
    text = path.read_text(encoding="utf-8")

    def present(p: str) -> bool:
        target = Path(p).expanduser()
        return (target if target.is_absolute() else root / target).exists()

    return hd.check_body(text, present, limits)


def list_memos(folder: Path) -> list[dict[str, Any]]:
    """保存先の直下の生きている文書の名・目的・最後の更新・状態・関係する Issue・中継の wrapper。

    直下の `*.md` だけを読む（終わった文書を移す `done/` の下は読まない）。退避先（`<名>-history.md`）と、頭書きの状態が
    終わった（`done`）文書は出さない。頭書きの無い文書も名だけで並べ、欠けた値は None にする（`check` が欠けを指摘する）。名の順に並べる。
    """
    if not folder.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(folder.glob("*.md")):
        if not path.is_file() or path.name.endswith(HISTORY_SUFFIX):
            continue
        head = hd.parse_head(path.read_text(encoding="utf-8")).values
        if head.get("status") == hd.DONE:
            continue
        out.append({"name": path.name} | {key: _value(key, head.get(key)) for key in hd.HEAD_KEYS})
    return out


class Histories(NamedTuple):
    """引継ぎ文書 1 本の本体 `body` と、履歴のファイル `files`。まとめる先は `target`。"""

    body: Path
    files: tuple[Path, ...]

    @property
    def target(self) -> Path:
        """履歴を 1 本にまとめる先（`<名>-history.md`）。"""
        return self.body.with_name(self.body.stem + HISTORY_SUFFIX)


def live_histories(folder: Path) -> list[Histories]:
    """保存先の直下の生きている文書のうち、履歴のあるもの。

    別の名前の履歴は、頭書きの無い `<名>-history*.md` と、頭書きも自分の本体も無く、1 本の本体だけが名を挙げる
    `*history*.md` を、その文書のものとする。どの文書のものか決まらないファイルは含めない（ほかの会話の履歴に触れない）。"""
    texts = {p: p.read_text(encoding="utf-8") for p in sorted(folder.glob("*.md")) if p.is_file() and not p.is_symlink()}
    live = [one for one in _owned_histories(texts) if hd.parse_head(texts[one.body]).values.get("status") != hd.DONE]
    return [one._replace(files=tuple(sorted(one.files, key=lambda p: (p != one.target, p.name)))) for one in live]


def _owned_histories(texts: Mapping[Path, str]) -> list[Histories]:
    """ファイルの本文 `texts` を本体と履歴に分けた、履歴のある本体とその履歴（読んだ順）。"""
    loose = [p for p, text in texts.items() if "history" in p.stem and not text.startswith("---")]
    bodies = [p for p in texts if p not in loose]
    owned: dict[Path, list[Path]] = {body: [] for body in bodies}
    for path in loose:
        if (owner := _body_of_history(path, bodies, texts)) is not None:
            owned[owner].append(path)
    return [Histories(body, tuple(files)) for body, files in owned.items() if files]


def _body_of_history(path: Path, bodies: Sequence[Path], texts: Mapping[Path, str]) -> Optional[Path]:
    """履歴 `path` を持つ本体。決まらなければ None。"""
    marker = HISTORY_SUFFIX.removesuffix(".md")
    named = [body for body in bodies if path.name.startswith(body.stem + marker)]
    if named:
        return max(named, key=lambda body: len(body.stem))
    if (path.parent / DONE_DIR / f"{path.stem.partition(marker)[0]}.md").exists():
        return None
    told = [body for body in bodies if name_pattern(path.name).search(texts[body])]
    return told[0] if len(told) == 1 else None


def name_pattern(name: str) -> re.Pattern[str]:
    """本文が保存先の直下のファイル `name` を指す所。`done/` の下と、より長い名前の一部は当てない。"""
    return re.compile(rf"(?<![\w.-])(?<!{DONE_DIR}/){re.escape(name)}(?![\w-])")


def _value(key: str, value: Any) -> Any:
    """一覧に載せる頭書きの値。並びの項目（`issues`）は並びだけを、ほかは文字にする（YAML が時刻として読んだ値も文字に戻す）。無ければ None。"""
    if hd.HEAD_KEYS[key] is list:
        return value if isinstance(value, list) else None
    return None if value is None or value == "" else str(value)


def trim_file(path: Path, history: Path) -> list[str]:
    """テンプレートに無いセクションを退避先の末尾へ移し、移したセクションの見出しを返す。移すセクションが無ければ何も書かない。

    退避先へ書けなければ `OSError`（本体は書き換えない）。退避先が本体と同じファイル（相対・絶対・リンク経由を
    問わない）なら、本体の書き換えが退避したセクションを消すため、何も書かずに `OSError` で止まる。
    """
    if history.resolve() == path.resolve():
        raise OSError(f"退避先が引継ぎ文書と同じファイル: {history}")
    text = path.read_text(encoding="utf-8")
    kept, moved = hd.trim(text)
    if not moved:
        return []
    history.parent.mkdir(parents=True, exist_ok=True)
    with history.open("a", encoding="utf-8") as f:
        f.write("\n\n".join(moved) + "\n\n")
    path.write_text(kept, encoding="utf-8")
    return [block.splitlines()[0] for block in moved]
