"""引継ぎ文書を確かめる口・一覧する口と、テンプレートに無いセクションを退避する口（N8a・#1785・#1835・#6136）。

本文に書いたパスは、リポジトリの根からの相対パス（絶対パスはそのまま）で実在を確かめる。退避は退避先を先に
書き、書けてから本体を書き換える（退避先を書けなければ本体を変えない）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ndf.contracts import limits as limits_mod
from ndf.domains.records import handoff_decide as hd

# 退避先（`<名>-history.md`）の名の末尾。一覧に出さない
HISTORY_SUFFIX = "-history.md"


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
