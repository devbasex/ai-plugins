"""ラウンドのレビューの範囲の判断（#3181。純粋な関数）。

1 ラウンド目は PR の全差分を見る。2 ラウンド目以降は前の head からの差分へ絞る。ただし設計の PR では、変わった
文書のどのセクションも少なくとも 1 回は詳細レビューを通るまで全差分を見続ける（モデルレビューの指摘で詳細レビューへ
進まなかったセクションを、前の head からの差分だけを見て残したまま収束させない）。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from markdown_it import MarkdownIt

from ndf.core import route
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import store
from ndf.domains.records import mvv_decide

FULL = "full"
SINCE = "since"
# ラウンドの記録のキー（そのラウンドの比較基点。`--base` と HEAD の merge-base の SHA。ブランチ名だと参照先が動いても
# 同じ値になり、変わった PR の全差分を見落とす。PR 3944 の r2-1）
BASE = route.BASE
# ラウンドの記録のキー（そのラウンドを読んだ相手役の並び。PR 3944 の r2-2）
REVIEWERS = "reviewers"
# ラウンドの記録のキー（そのラウンドに claude が座っている、埋めた席の並び。`Filled.record()` の形。#3955）
FILLED = "filled"
# ラウンドの記録のキー（そのラウンドで相手役へ渡したレビューの重点。重点を変えた打ち直しは前の収束も差分の起点も使わない。
# PR 3944 の r4-3）
FOCUS = "focus"
# ラウンドの記録のキー（そのラウンドで渡したレビューの単位の指示を見分ける値。`unit_id`。単位の指示が無ければ書かない。#4369）
UNIT = "unit"
# ラウンドの記録のキー（そのラウンドの起動が実際に読んだ PR。`<所有者>/<リポジトリ>#<番号>`。読めなければ書かない。#4369）
PR = "pr"
# ラウンドの記録のキー（そのラウンドを回したときの状態の今の PR 番号。巻き直し `state-file --current` の前後を見分ける。#3780）
PR_NUMBER = "pr_number"
# ラウンドの記録のキー（そのラウンドの起動が読んだ PR が開いていたか。HEAD がマージ先の先頭の祖先のラウンドだけに書く。fast-forward
# でマージした直後は、開いていればマージ先の変更を差し引くので、開閉で読む範囲が変わる。分かれた履歴は開閉によらず同じ範囲を読むので
# 書かない。記録の無いラウンドは差し引かなかった（偽）とみなす。#4721 の決定 2・PR 5577 の r1-2・r2-3・r2-5）
OPENED = "pr_opened"
# ラウンドの記録のキー（そのラウンドの head と、差分の比較に使ったマージ先の先頭の merge-base。マージ先から差し引く範囲を決める。
# `--base` を集めた時点に固定すると、PR をマージした後も比較基点 `BASE` は変わらないが、これが変わり、差し引いた変更が差分に戻る。
# 記録の無いラウンド（これを足す前のバージョンが書いた）は照らさない。PR 5577 の r3-1）
TARGET_BASE = "target_base"
# ラウンドの記録のキー（そのラウンドのレビューに使った MVV。#4076）と、その中身のキー。`MVV_ID` は MVV を見分ける値
# （`mvv_decide.identity_of`）、`MVV_BRANCH` は MVV を読んだブランチ（`--base` がコミットのときに、`review-scope` が
# GitHub へ問い合わせずに同じブランチの MVV を読むのに使う）。MVV を読んだブランチはそのラウンドの比較元のブランチと同じ値なので、
# 比較元のブランチの記録もこのキーだけにする（`--follow-base` の起動は PR の今のマージ先。マージ先が変わると merge-base が
# 同じでも PR の差分の相手が変わるので、名前でも比べる。別のキーを足すと、足す前のバージョンが書いたラウンドを使えない。#3702・PR 4638 の r1-4・r1-5）
MVV = "mvv"
MVV_ID = "id"
MVV_BRANCH = "mvv_branch"
# 今の MVV を確かめられないときの、MVV を見分ける値。どの記録とも違うとみなし、前のラウンドを使わない
UNKNOWN_MVV = ""
# MVV の記録の無いラウンド（記録を足す前のバージョンが書いた）の、MVV を見分ける値
_NO_MVV = mvv_decide.identity_of(mvv_decide.State.ABSENT)
# 承認済みの MVV の、MVV を見分ける値の始まり
_APPROVED = f"{mvv_decide.State.APPROVED}:"
# Markdown の解析（`adapters/markdown.py` と同じ CommonMark。判断のモジュールは adapters を読めないので markdown-it-py を直接使う）
_MARKDOWN = MarkdownIt()  # 既定の設定が CommonMark
_HEADING_TAGS = frozenset(f"h{n}" for n in range(1, 7))


class Scope(NamedTuple):
    """`kind` は `FULL`（全差分）か `SINCE`（`base` からの差分）。`unreviewed` は詳細レビューをまだ通らないセクション。"""

    kind: str
    base: Optional[str]
    unreviewed: tuple[str, ...]


def _text_lines(text: str) -> list[str]:
    """markdown-it と同じ数え方の行（改行は `\\r\\n`・`\\r`・`\\n`。末尾の改行の後は行にしない）。"""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    return lines[:-1] if lines and not lines[-1] else lines


def _front_matter_end(lines: Sequence[str]) -> int:
    """先頭の YAML front matter の後の行の番号（front matter が無ければ 0）。"""
    if not lines or lines[0].strip() != "---":
        return 0
    close = next((i for i in range(1, len(lines)) if lines[i].strip() in ("---", "...")), None)
    return close + 1 if close is not None else 0


def _lines(text: str) -> Iterator[tuple[str, Optional[tuple[int, str]]]]:
    """本文の各行と、その行が見出しの始まりなら（見出しの深さ, 見出し）。見出しと行の位置は markdown-it-py（`adapters/markdown.py`
    と同じ CommonMark の解析）で決め、ATX と Setext の見出しを、文書の最上位にあるものだけ数える（PR 4638 の r1-9）。コードブロック
    （囲み・インデント）・引用・リストの中と、先頭の YAML front matter の中は見出しでない。レビューの対象のセクション
    （`sections_of`）と、起点どうしの本文の比較（`_bodies`）は、この判定だけでセクションを分ける（PR 4638 の r6-3）。"""
    lines = _text_lines(text)
    skip = _front_matter_end(lines)
    # front matter は空行にして解析し、行の位置を変えない（CommonMark は front matter を `---` の区切り線と見出しに読む）
    tokens = _MARKDOWN.parse("\n".join([""] * skip + list(lines[skip:])))
    starts: dict[int, tuple[int, str]] = {}
    for i, token in enumerate(tokens):
        # 見出しの開きのトークン（`h1`〜`h6` の開き）
        if token.nesting == 1 and token.tag in _HEADING_TAGS and token.level == 0 and token.map is not None:
            title = " ".join(tokens[i + 1].content.split())
            if title:
                starts[token.map[0]] = (int(token.tag[1:]), title)
    for i, line in enumerate(lines):
        yield line, starts.get(i)


def sections_of(path: str, text: str) -> list[str]:
    """Markdown の見出しを `<パス>#<見出し>` の並びにする（コードブロックの中の `#` は見出しでない）。"""
    return [f"{path}#{heading[1]}" for _, heading in _lines(text) if heading is not None]


def reviewed_of(state: Mapping[str, Any], mvv: Optional[str] = None, base_branch: Optional[str] = None) -> set[str]:
    """状態ファイルの中身から、前のラウンドまでに詳細レビューを通ったセクション（並びでなければ無し）。今の MVV を見分ける
    値 `mvv`（None は確かめない）と違う MVV で通ったセクションは、通っていないとみなす（#4076）。今の比較元のブランチ
    `base_branch`（None は確かめない）と違う比較元で通ったセクションも、通っていないとみなす。`run` と `review-scope` は
    差分の起点も照らす `reviewed_for` から呼ぶ（#3702・PR 4638 の r2-2・r3-1）。"""
    if mvv is not None and _known(state.get(store.REVIEWED_MVV)) != mvv:
        return set()
    if base_branch is not None and state.get(store.REVIEWED_BASE_BRANCH) != base_branch:
        return set()
    return set(store.list_of(state, store.REVIEWED))


# 2 つの起点の間で変わった文書の、それぞれの起点の本文（`パス → (記録の起点の本文, 今の起点の本文)`。無いファイルは None）を
# 読む関数。引数は記録の起点・今の起点・引き継ぐ候補のセクション。読めなければ None を返す
BaseTexts = Callable[[str, str, Collection[str]], Optional[Mapping[str, tuple[Optional[str], Optional[str]]]]]


def reviewed_for(state: Mapping[str, Any], basis: Basis, read: Optional[BaseTexts] = None) -> set[str]:
    """`run` と `review-scope` が共通に使う、今の起動で引き継げる詳細レビューの記録（PR 4638 の r2-1・r3-1・r4-1・r5-1）。MVV と
    比較元のブランチを `basis` で照らし、差分の起点（`basis.base`。merge-base の SHA）も照らす。記録の起点が今の起点と同じなら
    すべて引き継ぐ。違えば、2 つの起点でセクションの本文が同じものだけ引き継ぐ。同じ HEAD に対するそのセクションの差分は、
    起点の本文が同じなら同じだからである。記録の起点が今の起点の祖先かでは決めない（起点 A で 0、途中の B で 1、HEAD で 0 なら、
    B を起点にした差分にだけ 1 から 0 への変更が現れる。r4-1）。本文を読めない（`read` が無い・None を返す）ときと、起点を
    記録しない前のバージョンの記録は引き継がない。`--base` がブランチかコミットかは問わない。"""
    kept = reviewed_of(state, basis.mvv, basis.base_branch)
    if not kept or basis.base is None:
        return kept
    start = state.get(store.REVIEWED_BASE_COMMIT)
    if not isinstance(start, str) or not start:
        return set()
    if start == basis.base:
        return kept
    texts = read(start, basis.base, kept) if read is not None else None
    if texts is None:
        return set()
    moved = {s for path, (before, after) in texts.items() for s in _changed_sections(path, before, after)}
    return kept - moved


def _bodies(path: str, text: Optional[str]) -> dict[str, list[tuple[tuple[str, ...], list[str]]]]:
    """セクション（`sections_of` と同じ `<パス>#<見出し>`）ごとの、親の見出しの並びと本文の行（見出しの行から次の見出しの前まで。
    同じ見出しがいくつあれば、その数だけ並べる）。本文が無ければ空。親の見出しも比べるのは、同じ本文のセクションを別の親の
    見出しの下へ移すと、手順などの適用先が変わるためである（PR 4638 の r6-1）。"""
    out: dict[str, list[tuple[tuple[str, ...], list[str]]]] = {}
    parents: list[tuple[int, str]] = []
    current: Optional[list[str]] = None
    for line, heading in _lines(text) if text is not None else ():
        if heading is not None:
            while parents and parents[-1][0] >= heading[0]:
                parents.pop()
            current = []
            out.setdefault(f"{path}#{heading[1]}", []).append((tuple(t for _, t in parents), current))
            parents.append(heading)
        if current is not None:
            current.append(line)
    return out


def _changed_sections(path: str, before: Optional[str], after: Optional[str]) -> set[str]:
    """2 つの本文で、親の見出しの並びか本文が違うセクション（片方にしか無いものも）。"""
    old, new = _bodies(path, before), _bodies(path, after)
    return {s for s in old.keys() | new.keys() if old.get(s) != new.get(s)}


def _known(value: object) -> str:
    """記録された、MVV を見分ける値。記録が無ければ、MVV が無いときの値とみなす。"""
    return value if isinstance(value, str) and value else _NO_MVV


def _mvv_record(record: object) -> Mapping[str, Any]:
    """ラウンドの記録にある MVV の記録（無ければ空）。"""
    held = record.get(MVV) if isinstance(record, Mapping) else None
    return held if isinstance(held, Mapping) else {}


def mvv_branch(state: Mapping[str, Any]) -> Optional[str]:
    """最後に MVV を読んだブランチ（記録が無ければ None）。"""
    names = [_mvv_record(r).get(MVV_BRANCH) for r in store.list_of(state, store.ROUNDS)]
    return next((n for n in reversed(names) if isinstance(n, str) and n), None)


class Filled(NamedTuple):
    """埋めた席 1 件。`seat` は席の名前、`absent` は欠けた相手役（`allowed` のために起動の前に埋めたときは None）、`reason` は理由。"""

    seat: str
    absent: Optional[str]
    reason: str

    def record(self) -> dict[str, Any]:
        return {"seat": self.seat, "for": self.absent, "reason": self.reason}


def filled_of(record: Mapping[str, Any]) -> list[Filled]:
    """ラウンドの記録の埋めた席（形の違う要素は飛ばす）。"""
    out = []
    for f in store.list_of(record, FILLED):
        if isinstance(f, Mapping) and isinstance(f.get("seat"), str):
            absent, reason = f.get("for"), f.get("reason")
            out.append(Filled(f["seat"], absent if isinstance(absent, str) else None, reason if isinstance(reason, str) else ""))
    return out


def stand_ins(record: Mapping[str, Any]) -> list[frozenset[str]]:
    """ラウンドの席ごとの、割り当ててよい今回の席の名前の候補（埋めた席で欠けた相手役があれば、席の名前とその相手役）。"""
    absent = {f.seat: f.absent for f in filled_of(record) if f.absent is not None}
    return [frozenset({s, absent[s]} if s in absent else {s}) for s in store.list_of(record, REVIEWERS) if isinstance(s, str)]


def assignable(seats: Collection[str], options: Sequence[Collection[str]]) -> bool:
    """`seats` の全員を、名前を候補に含む `options` の別々の要素へ割り当てられるか（2 部グラフの最大マッチング）。"""
    owner: dict[int, str] = {}

    def place(seat: str, seen: set[int]) -> bool:
        for i, names in enumerate(options):
            if seat in names and i not in seen:
                seen.add(i)
                if i not in owner or place(owner[i], seen):
                    owner[i] = seat
                    return True
        return False

    return all(place(s, set()) for s in seats)


def unit_id(unit: str) -> str:
    """レビューの単位の指示の中身を見分ける値（指示が無ければ空）。"""
    return hashlib.sha256(unit.encode("utf-8")).hexdigest() if unit else ""


class Basis(NamedTuple):
    """前のラウンドの head を差分の起点や収束の再利用に使える条件（今回の値。None は確かめない）。`base` は比較基点
    （merge-base の SHA。PR 3944 の r2-1）、`reviewers` は今回の相手役（r2-2）、`focus` は今回の重点（r4-3）、`mvv` は今の
    MVV を見分ける値（確かめられなければ `UNKNOWN_MVV`。#4076）。`stand_in` が真なら、前のラウンドの埋めた席を、席の名前か
    欠けた相手役のどちらか一方として今回の席に割り当てる（同じ head の打ち直しの再利用だけが使う。#3955）。`unit` は今回の
    単位の指示を見分ける値（`unit_id`。#4369）。`pr` は今回確認できた PR の識別子（確認できなければ None。
    #4369）で、`pr_optional` が真なら識別子の記録の無いラウンドも合う（読んだ PR の確認を求めない起動）。`number` は状態の
    今の PR 番号（`current_number`）、`rewound` はその番号が巻き直し後のものか（`is_rewound`。#3780）。
    `base_branch` は今回の比較元のブランチ（`run` と `review-scope` はいつも渡す。#3702・PR 4638 の r1-1）。`opened` は今回
    読んだ PR が開いていたか（None は確かめない。開閉で範囲の変わらない履歴と、開閉を読まない `review-scope`。PR 5577 の r1-2）。
    `target_base` は今回の head とマージ先の先頭の merge-base（None は確かめない。PR 5577 の r3-1）。"""

    base: Optional[str] = None
    reviewers: Optional[Collection[str]] = None
    focus: Optional[Sequence[str]] = None
    mvv: Optional[str] = None
    stand_in: bool = False
    unit: Optional[str] = None
    pr: Optional[str] = None
    number: Optional[int] = None
    pr_optional: bool = False
    rewound: bool = False
    base_branch: Optional[str] = None
    opened: Optional[bool] = None
    target_base: Optional[str] = None


def current_number(state: Mapping[str, Any]) -> Optional[int]:
    """状態の今の PR 番号（巻き直していなければ元の番号）。無ければ None。"""
    for key in (store.CURRENT_KEY, store.ORIGIN_KEY):
        if type(state.get(key)) is int:
            return state[key]
    return None


def is_rewound(state: Mapping[str, Any]) -> bool:
    """状態の今の PR 番号が、元の番号から巻き直した後のものか。"""
    origin = state.get(store.ORIGIN_KEY)
    return type(origin) is int and current_number(state) != origin


def _number_of(record: Mapping[str, Any]) -> Optional[int]:
    """ラウンドを回した PR の番号。番号の記録（`PR_NUMBER`）の無い旧形式は、読んだ PR（`PR`）の番号。どちらも無ければ None。"""
    if PR_NUMBER in record:
        return record[PR_NUMBER]
    number = str(record[PR]).rpartition("#")[2] if PR in record else ""
    return int(number) if number.isdecimal() else None


def _same_pr(record: Mapping[str, Any], basis: Basis) -> bool:
    """ラウンドが今回と同じ PR のものか。巻き直しは今の番号で見分ける（PR を読めなくても分かる）。巻き直し済みで番号を特定
    できないラウンドは、同じ PR とみなさない。読んだ PR は、リポジトリ名の大文字小文字を区別せずに照らす。"""
    if basis.number is not None:
        number = _number_of(record)
        if basis.rewound if number is None else number != basis.number:
            return False
    if basis.pr is None:
        return True
    return str(record[PR]).casefold() == basis.pr.casefold() if PR in record else basis.pr_optional


# 差し引いた範囲を記録から決められない（`TARGET_BASE` を書く前のバージョンの記録。PR 5577 の r4-2）
UNSURE = "?"


def _end_of(record: Mapping[str, Any], target_now: Optional[str]) -> Optional[str]:
    """ラウンドがマージ先から差し引いた変更の終わりのコミット（比較基点からこのコミットまでにマージ先で入った変更を差し引いた）。
    差し引かなかったら None、記録から決められなければ `UNSURE`（PR 5577 の r4-1〜r4-3）。

    `git_merge.merged_start` と同じ決め方をする。merge-base（`TARGET_BASE`）が比較基点なら差し引かない。head なら、開いていたときだけ
    head まで差し引く。ほかは merge-base まで差し引く。`TARGET_BASE` の無い記録は、今の merge-base `target_now` がその比較基点と同じ
    ときだけ、差し引かなかったと決める（マージ先が先へ進むだけなら、当時の merge-base は今の merge-base の祖先である）。"""
    if TARGET_BASE not in record:
        return None if target_now is not None and target_now == record.get(BASE) else UNSURE
    target = record[TARGET_BASE]
    if target == record.get(BASE):
        return None
    if target == record.get("head"):
        return target if record.get(OPENED) is True else None
    return target


def _end_now(basis: Basis) -> Optional[str]:
    """今回マージ先から差し引く変更の終わりのコミット（差し引かなければ None。`basis.target_base` があるときだけ呼ぶ）。`opened` は
    merge-base が head のときだけ書くので、偽なら差し引かず、真なら head（＝merge-base）まで差し引く。"""
    if basis.target_base == basis.base or basis.opened is False:
        return None
    return basis.target_base


def _same_subtraction(record: Mapping[str, Any], basis: Basis) -> bool:
    """ラウンドを読んだときと今回とで、マージ先から実際に差し引いた範囲が同じか（PR 5577 の r1-2・r3-1・r4-3）。比較基点は
    `_matches` が照らすので、差し引いた変更の終わりを比べる。merge-base の SHA が変わっても、どちらも差し引かなければ同じである
    （マージ先を取り込まずに収束した PR を、マージした後に読み直す。r4-4）。記録から決められなければ違うとみなす（r4-2）。"""
    if basis.target_base is None:
        return True
    end = _end_of(record, basis.target_base)
    return end != UNSURE and end == _end_now(basis)


def restored(record: Mapping[str, Any], basis: Basis) -> bool | tuple[str, str]:
    """前のラウンドの head を差分の起点にすると、そのラウンドが差し引いたマージ先の変更が今回の全差分に戻り、誰も読まないか
    （PR 5577 の r3-1・r4-1・r4-2）。真なら起点にしない。`(前, 今)` なら、前が今の祖先でなければ戻る（呼び手が Git で確かめる）。

    head が進むと merge-base も変わるので、一致では照らさない。前のラウンドが差し引いた変更の終わり（`_end_of`）が、今回の全差分が
    除く範囲の終わりの祖先なら戻らない。今回の終わりは、差し引かない（merge-base が head で PR が閉じている）なら比較基点、ほかは
    merge-base である。マージ先をリベースして merge-base が前へ戻ると、前に差し引いた変更が戻る。`basis.target_base` の無い起動
    （確かめない）は戻らないとみなす。

    `TARGET_BASE` の無い記録は、差し引いたとしても当時の merge-base まで（マージ先が先へ進むだけなら、今の merge-base の祖先）
    なので、今回も merge-base まで差し引くなら戻らない。今回が差し引かない（PR が閉じて merge-base が head）ときだけ、差し引か
    なかったと決められなければ戻るとみなす（PR 5577 の r4-2）。"""
    if basis.target_base is None:
        return False
    if TARGET_BASE not in record and basis.opened is not False:
        return False
    end = _end_of(record, basis.target_base)
    if end is None:
        return False
    later = basis.base if basis.opened is False else basis.target_base
    if end == UNSURE or later is None:
        return True
    return False if end == later else (end, later)


def subtracted(record: Mapping[str, Any], target_now: Optional[str] = None) -> bool:
    """ラウンドがマージ先の変更を差し引いて読んだとみなすか（決められない記録も含む）。`target_now` は今の merge-base（`_end_of`）。"""
    return _end_of(record, target_now) is not None


def _matches(record: Mapping[str, Any], basis: Basis, checked: bool = True) -> bool:
    """ラウンドの記録が `basis` に合うか。`basis` の値があれば、比較基点（`BASE`）が違う・そのラウンドを読んだ相手役
    （`REVIEWERS`）に無い相手役がいる・重点（`FOCUS`）か単位の指示（`UNIT`）か読んだ PR（`PR`）か MVV（`MVV`）か比較元のブランチ
    （`MVV_BRANCH`）が違うときは合わない。承認済みの MVV があるのに、
    そのラウンドの head で根拠の記述を確かめ終えていない（`finish_decide.MVV_CHECKED`）ときも合わない（#4090）。`checked` が
    偽なら、確かめ終えたかは見ない。"""
    if basis.base is not None and record.get(BASE) != basis.base:
        return False
    if basis.reviewers is not None and not _seated_read(record, basis):
        return False
    if basis.focus is not None and store.list_of(record, FOCUS) != list(basis.focus):
        return False
    # 単位の指示の無いラウンドはキーを持たず、指示の無い起動（`unit_id` は空）と合う
    if basis.unit is not None and (record[UNIT] if UNIT in record else "") != basis.unit:
        return False
    if not _same_pr(record, basis) or not _same_subtraction(record, basis):
        return False
    if basis.base_branch is not None and _mvv_record(record).get(MVV_BRANCH) != basis.base_branch:
        return False
    if basis.mvv is None:
        return True
    if _known(_mvv_record(record).get(MVV_ID)) != basis.mvv:
        return False
    return not checked or not basis.mvv.startswith(_APPROVED) or record.get(fin.MVV_CHECKED) is True


def same_review(record: Mapping[str, Any], basis: Basis) -> bool:
    """判定待ちで残した相手役の結果が、今回の条件 `basis` で読んだものか。根拠の記述を確かめ終えたかは見ない。head が PR に
    届いていないと確かめ終えないが、相手役が読んだ差分と指示は変わらない（#4363）。"""
    return _matches(record, basis, checked=False)


def _seated_read(record: Mapping[str, Any], basis: Basis) -> bool:
    """今回の席（`basis.reviewers`）の全員がそのラウンドを読んだか。"""
    seats = set(basis.reviewers) if basis.reviewers is not None else set()
    if basis.stand_in:
        return assignable(seats, stand_ins(record))
    return seats <= set(store.list_of(record, REVIEWERS))


def _last_read(state: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """相手役の全員が読めた最後のラウンドの記録（無ければ None）。"""
    for r in reversed(store.list_of(state, store.ROUNDS)):
        if isinstance(r, Mapping) and r.get("verdict") != fin.INCOMPLETE_REVIEWERS:
            return r
    return None


def origin_record(state: Mapping[str, Any], basis: Basis) -> Optional[Mapping[str, Any]]:
    """差分の起点にするラウンドの記録（#3780）。相手役の全員が読めた最後のラウンドで、今回の席（`basis.reviewers`）の全員が
    読み、読んだ PR（`basis.pr`）と比較元のブランチ（`basis.base_branch`）が同じで、差し引いた変更が戻らない（`restored` が真でない。
    祖先の確かめが要る組は `round_scope.read_origin` が確かめる）ものを返し、ほかは None。比較基点・重点・単位の
    指示・MVV は見ない。収束を使い回す条件（`read_by_all_head`）と違い、一度も読まれていない内容が残る場合だけ起点を無くす。
    比較元のブランチが変われば、新しい比較元から入った変更を前の head からの差分で見落とさないよう全差分にする（#3702 に合わせる）。"""
    record = _last_read(state)
    if record is None or not record.get("head"):
        return None
    if basis.reviewers is not None and not _seated_read(record, basis):
        return None
    if basis.base_branch is not None and _mvv_record(record).get(MVV_BRANCH) != basis.base_branch:
        return None
    return record if _same_pr(record, basis) and restored(record, basis) is not True else None


def starts_from_signed_off(record: Mapping[str, Any], basis: Basis) -> bool:
    """起点のラウンドの責了としたコミットを差分の起点にしてよい条件（比較基点・相手役・重点・単位の指示・対象の PR・比較元の
    ブランチが今と同じ。#4850 の決定 8）。違えば相手役が読んだ head を起点にして、責了の修正も読ませる。"""
    return _matches(record, basis._replace(mvv=None), checked=False)


def read_by_all_record(state: Mapping[str, Any], basis: Basis = Basis()) -> Optional[Mapping[str, Any]]:
    """相手役の全員が読めた最後のラウンドの記録（無ければ None）。読めなかった相手役のいるラウンド
    （`finish_decide.INCOMPLETE_REVIEWERS`）の head を起点にすると、同じ head で打ち直したときに空の差分が渡り、
    読めなかった相手役が元の差分を一度も読まずに収束できるため、飛ばす（#3941）。そのラウンドの記録が `basis` に合わなければ
    （`_matches`）None。収束の使い回しと設計の PR の差分の起点が使う（実装の PR の起点は `origin_record`。#3780）。"""
    r = _last_read(state)
    return r if r is not None and r.get("head") and _matches(r, basis) else None


def read_by_all_head(state: Mapping[str, Any], basis: Basis = Basis()) -> Optional[str]:
    """`read_by_all_record` のラウンドの head（無ければ None）。"""
    r = read_by_all_record(state, basis)
    head = None if r is None else r.get("head")
    return head if isinstance(head, str) else None


def same_conditions(record: Mapping[str, Any], basis: Basis, digest: str, checked: bool = False) -> Optional[bool]:
    """ラウンドの記録のレビューの条件とラウンドテストの設定のハッシュが、今回（`basis`・`digest`）と同じか（#5108 の決定 1 の (3)）。
    先に条件を比べ、合わなければ（`_matches`）偽。合えば、記録のハッシュ（ラウンドテストの記録の `settings`、無ければ
    `finish_decide.STOPPED_TEST_SETTINGS`）が `digest` と同じかを返し、ハッシュが記録に無ければ None。`checked` は MVV の根拠の
    確かめを見るか（`reusable_record` だけが真を渡す）。"""
    if not _matches(record, basis, checked):
        return False
    tests = record.get(fin.TESTS)
    stored = tests.get("settings") if isinstance(tests, Mapping) else None
    if stored is None:
        stored = record.get(fin.STOPPED_TEST_SETTINGS)
    return None if stored is None else stored == digest


def reusable_record(record: Mapping[str, Any], basis: Basis, head: str, digest: str) -> bool:
    """前回の結果を返せる記録か（#4850 の決定 3・6・不変条件 I3）。収束で終わったラウンドならその head、責了で終わったラウンドなら
    責了としたコミット（`signed_off.commit`。修正の前に相手役が読んだ head は違ってよい）が今の HEAD で、記録が `basis` に合い
    （`_matches`。責了の MVV の根拠の確かめは `signed_off.mvv_checked` で見る）、そのラウンドテストの記録がそのコミット・同じ設定の
    ハッシュ `digest` で成功か対象なしか手段なしのときだけ真。テストの記録の無い記録（ラウンドテストを足す前に書いた記録）は偽で、
    テストを実行し直す。"""
    verdict, signed = record.get("verdict"), record.get(fin.SIGNED)
    if verdict == fin.SIGNED_OFF and isinstance(signed, Mapping):
        read, record = signed.get("commit"), {**record, fin.MVV_CHECKED: signed.get(fin.MVV_CHECKED)}
    else:
        read = record.get("head") if verdict == fin.CONVERGED else None
    tests = record.get(fin.TESTS)
    if read != head or not isinstance(tests, Mapping) or not same_conditions(record, basis, digest, checked=True):
        return False
    return tests.get("head") == head and tests.get("status") in fin.TESTS_SETTLED


def review_scope(every_section: bool, round_no: int, prev_head: Optional[str], sections: Iterable[str], reviewed: Collection[str]) -> Scope:
    """ラウンド `round_no`（1 から）の範囲。`every_section`（設計の PR）なら、`reviewed`（前のラウンドまでに詳細レビューを
    通ったセクション）に無いセクションが残る間は全差分を見る。"""
    unreviewed = tuple(s for s in sections if s not in reviewed) if every_section else ()
    if round_no <= 1 or not prev_head or unreviewed:
        return Scope(FULL, None, unreviewed)
    return Scope(SINCE, prev_head, ())


def oversized(lengths: Mapping[str, int], limit: int) -> list[tuple[str, int]]:
    """行数が `limit` を超える文書（パスと行数。`lengths` の順）。設計文書が長すぎることを知らせる（止めない。#3941）。"""
    return [(path, n) for path, n in lengths.items() if n > limit]
