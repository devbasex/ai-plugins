"""引継ぎ文書の本体の検査と退避の判断（純粋な関数。N8a・#1785・#1835・#6136）。

引継ぎ文書はセグメントの頭で毎回読まれるため、行数とバイト数の上限で大きさを抑える。テンプレートに無いセクション（「セッション 95 の
記録」など）と「前の会話の進み」は退避先へ移し、本体にはテンプレートのセクションだけを残す。本文に書いたパス（「作成済み」と
書いたファイル）が無ければ、書いた直後と読む時点の両方で気付けるよう違反にする。

役割を分ける（#6136）。計画・キュー・実行・バージョン・費用は DBOS の記録（`ndf supervisor --status`・`ndf run --status`）、Issue ごとの決定は
Issue の本文が持つ。引継ぎ文書はそれらに無いもの（利用者の指示と決定の経緯・次の段取り・会話の中の約束・運用の知見）だけを持ち、
状態は読むコマンドだけを書く。状態の写しを置くセクション（見出しの頭が `STATE_HEADS`）は違反にする。
引継ぎ文書の先頭の頭書き（`---` で囲んだ YAML）は、目的・中継の wrapper・最後に書いた時刻・状態・関係する Issue を持つ。

セクションは見出しの頭で見分ける（#3843）。見出しがテンプレートの名前と同じか、名前の直後が空白・`（`・`(` なら
そのセクションとする（`## 次にやること（2026-11-19）` は「次にやること」、`## 次にやることメモ` はテンプレートに無い）。
"""

from __future__ import annotations

import re
from collections import Counter
from itertools import pairwise
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Optional

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

# テンプレートのセクション（この順で本体に残す）
TEMPLATE_SECTIONS = (
    "利用者の指示と決定の経緯",
    "次にやること",
    "会話の中の約束",
    "運用の知見",
    "共有文書",  # nd-doc で出した文書の URL と、まだ直す所（#6332。nd-doc の無い環境では書かない）
    "状態の読み方",
    "次に実行するコマンド",
)
# 必須のセクション（TEMPLATE_SECTIONS の部分集合で順も同じ）
REQUIRED_SECTIONS = (
    "利用者の指示と決定の経緯",
    "次にやること",
    "次に実行するコマンド",
)
# run・supervisor の状態の写しを置くセクションの見出しの頭。状態は DBOS の記録と Issue の本文から読む（#6136）
STATE_HEADS = ("課題の順", "現在地", "今の会話の進み", "流している", "実行中", "確かめ待ち", "キュー", "バージョン", "費用")
# 状態の写しの違反に添える読み方
STATE_READ = "ndf supervisor --status・ndf run --status と Issue の本文の「進行」で読み、文書には読むコマンドだけを書く"
# 頭書きの必須のキー（目的・中継の wrapper・最後に書いた時刻・状態・関係する Issue）と値の型。並び（関係する Issue）は空でよく、
# 文字は空を欠けとする。下は状態の値（続いている・終わった）
HEAD_KEYS: dict[str, type] = {"purpose": str, "wrapper": str, "written_at": str, "status": str, "issues": list}
ACTIVE, DONE = "active", "done"
STATUSES = (ACTIVE, DONE)
# 頭書きを囲む行
_FENCE = "---"
# 見出しの頭が当たる、名前の直後の文字（ほかに空白。str.isspace で全角の空白も含む）
_HEAD_FOLLOWERS = ("（", "(")
# 行内のコードのうち、パスとして実在を確かめる候補（/ を含むか、拡張子を持つ。空白・URL・置き換えるマーカーを含まない）。
# 候補はファイルを作ったと書いた行（_CREATED のどれかを含む行）からだけ取る。ほかの行の版数（`10.17.x`）・
# ブランチ（`origin/develop`）・属性（`facts.value`）はパスでないため数えない
_CREATED = ("作成済み", "作成した")
_CODE_SPAN = re.compile(r"`([^`\s]+)`")
_PATH_LIKE = re.compile(r"^[\w.~/-][\w./~-]*(?:/[\w.-]+|\.[A-Za-z0-9]{1,5})$")
_NOT_PATH = re.compile(r"://|[<>*?{}$|]|^-|^\.\.?$")
_H2 = re.compile(r"^## (.+?)\s*$")


@dataclass(frozen=True)
class Limits:
    """本体の上限（コントラクトの limits の handoff.lines・handoff.bytes）。"""

    max_lines: int
    max_bytes: int


@dataclass(frozen=True)
class Head:
    """先頭の頭書き。`values` は読んだマッピング（読めなければ空）、`problem` は無い・閉じていない・読めない理由（読めれば None）。"""

    values: Mapping[str, Any]
    problem: Optional[str] = None


@dataclass(frozen=True)
class CheckReport:
    """検査の結果。どれか 1 つでも当たれば通らない。"""

    violations: list[str] = field(default_factory=list)
    lines: int = 0
    bytes: int = 0
    missing_paths: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.violations and not self.missing_paths


def sections(text: str) -> list[tuple[str | None, list[str]]]:
    """本文を `## ` のセクションに分ける。先頭の見出し前の行は名前 None のセクション。コードブロックの中の `## ` は見出しにしない。"""
    out: list[tuple[str | None, list[str]]] = [(None, [])]
    fenced = False
    for line in text.splitlines():
        if line.startswith("```"):
            fenced = not fenced
        m = None if fenced else _H2.match(line)
        if m:
            out.append((m.group(1), [line]))
        else:
            out[-1][1].append(line)
    return out


def path_candidates(text: str) -> list[str]:
    """ファイルを作ったと書いた行の行内のコードから、パスの候補を出た順に重ねずに取り出す。"""
    seen: dict[str, None] = {}
    for line in text.splitlines():
        if not any(word in line for word in _CREATED):
            continue
        for m in _CODE_SPAN.finditer(line):
            token = m.group(1).rstrip(".,、。")
            if _PATH_LIKE.match(token) and not _NOT_PATH.search(token):
                seen.setdefault(token, None)
    return list(seen)


def section_of(heading: str) -> Optional[str]:
    """見出しの文（`## ` を除く）から、頭が当たるテンプレートのセクションの名前を返す。当たらなければ None。"""
    for name in TEMPLATE_SECTIONS:
        follower = heading[len(name) : len(name) + 1]
        if heading.startswith(name) and (not follower or follower.isspace() or follower in _HEAD_FOLLOWERS):
            return name
    return None


def _order_violations(names: list[str]) -> list[str]:
    """当たった見出しを上から読み、テンプレートの位置が前の見出しより前に戻るたびに 1 件。"""
    out: list[str] = []
    for before, after in pairwise(names):
        if TEMPLATE_SECTIONS.index(after) < TEMPLATE_SECTIONS.index(before):
            out.append(f"セクションの順が逆: {after} が {before} より前にある")
    return out


def state_head(heading: str) -> bool:
    """見出しの文が run・supervisor の状態の写しを置くセクションか（頭が `STATE_HEADS` のどれか）。"""
    return heading.startswith(STATE_HEADS)


def parse_head(text: str) -> Head:
    """先頭の `---` と次の `---` の間の YAML のマッピングを読む。無い・閉じていない・読めない・マッピングでなければ理由を持つ。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != _FENCE:
        return Head({}, "先頭が --- でない")
    end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == _FENCE), None)
    if end is None:
        return Head({}, "閉じる --- が無い")
    try:
        data = YAML(typ="safe", pure=True).load("\n".join(lines[1:end]))
    except YAMLError as exc:
        return Head({}, f"YAML を読めない: {exc}")
    if data is None:
        return Head({})
    if not isinstance(data, dict):
        return Head({}, "YAML のマッピングでない")
    return Head(data)


def head_violations(head: Head) -> list[str]:
    """頭書きの違反。`issues` は関係する Issue が無い会話もあるので空でよく、ほかのキーは空を欠けとする。"""
    if head.problem is not None:
        return [f"頭書きが無いか読めない（{head.problem}）: 先頭の --- で囲んだ YAML に {'・'.join(HEAD_KEYS)} を書く"]
    values = head.values
    out = [f"頭書きの項目が無い: {k}" for k, kind in HEAD_KEYS.items() if k not in values or (kind is str and values[k] in (None, ""))]
    if values.get("status") not in (None, "") and values.get("status") not in STATUSES:
        out.append(f"頭書きの status が {values.get('status')}: {' か '.join(STATUSES)} にする")
    return out


def _section_violations(headings: list[str]) -> list[str]:
    """見出しの違反。テンプレートに無い見出し（状態の写しを含む）・重なり・必須の欠け・順の逆の順に並べる。"""
    mapped = [(h, section_of(h)) for h in headings]
    names = [n for _, n in mapped if n is not None]
    return [
        *(
            f"run・supervisor の状態の写し: {h}（{STATE_READ}）" if state_head(h) else f"テンプレートに無いセクション: {h}"
            for h, n in mapped
            if n is None
        ),
        *(f"セクションが重なる: {n}" for n in sorted(n for n, c in Counter(names).items() if c > 1)),
        *(f"必須のセクションが無い: {n}" for n in REQUIRED_SECTIONS if n not in names),
        *_order_violations(names),
    ]


def check_body(text: str, present: Callable[[str], bool], limits: Limits) -> CheckReport:
    """頭書き・本体のセクションの形・状態の写し・行数・バイト数・本文に書いたパスの実在を確かめる。

    `present` はパスが実在するかを回答する。頭書きは本文の先頭から `parse_head` で読む。
    見出しは `section_of` でテンプレートの名前へ写してから、無い・重なる・必須の欠け・順の逆を数える。
    テンプレートに無い見出しのうち、頭が `STATE_HEADS` のものは状態の写しとして数える。
    """
    violations = head_violations(parse_head(text)) + _section_violations([h for h, _ in sections(text) if h is not None])
    lines = len(text.splitlines())
    size = len(text.encode("utf-8"))
    if lines > limits.max_lines:
        violations.append(f"行数が上限を超える: {lines} > {limits.max_lines}")
    if size > limits.max_bytes:
        violations.append(f"バイト数が上限を超える: {size} > {limits.max_bytes}")
    missing = [p for p in path_candidates(text) if not present(p)]
    return CheckReport(violations, lines, size, missing)


def trim(text: str) -> tuple[str, list[str]]:
    """本体に残す本文と、退避先へ移すセクション（見出しを含む本文）の一覧を返す。移すセクションが無ければ本文をそのまま返す。

    見出しの頭がテンプレートに当たらないセクション（「前の会話の進み」と状態の写しも当たらない）を移す。時点を足した見出し
    （`## 次にやること（2026-11-19）`）は残す。返す本文の `## ` のセクションはテンプレートのセクションだけになる。
    """
    kept: list[str] = []
    moved: list[str] = []
    for name, body in sections(text):
        if name is not None and section_of(name) is None:
            moved.append("\n".join(body).rstrip("\n"))
        else:
            kept += body
    if not moved:
        return text, []
    out = "\n".join(kept).rstrip("\n") + "\n"
    return out, moved
