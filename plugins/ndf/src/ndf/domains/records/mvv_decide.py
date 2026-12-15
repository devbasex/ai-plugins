"""MVV の記録の判断（純粋な関数。N8b・#2603）。

- 記録の `repo` はメインディレクトリのパスにする（worktree で打った記録も同じキーで数える。#2603）
- MVV の設定と本文から状態（承認済み・未承認・食い違い）と項目の一覧を決める
- cross-review の指摘のうち、プロジェクト MVV に反するとした指摘と根拠の記述の誤りを記録する形を決める。見送った指摘は
  改訂の兆候にも数える（#4076）
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.contracts import facts, internal
from ndf.domains.records import files
from ndf.domains.records import mvv_material_decide as mm


# cross-review の修正担当が、MVV の項目に反する指摘を見送った（「判定できない」と合わせて数える）
REVIEW_DISPUTED = "review_disputed"
# cross-review の指摘の記録の種類
MVV_REVIEW = "mvv-review"
# cross-review の指摘（ジャーナルの行）の欄: 反する項目・判定したときの MVV を見分ける値
REVIEW_ITEM, REVIEW_JUDGED = "mvv", "judged_mvv"
# 指摘の終わり方
REVIEW_FIXED, REVIEW_DEFERRED, REVIEW_UNRESOLVED = "fixed", "deferred", "unresolved"
# 同じキーの指摘が 2 件あるとき、後のものほど優先して記録する終わり方の順
_REVIEW_ORDER = (REVIEW_FIXED, REVIEW_UNRESOLVED, REVIEW_DEFERRED)
# 承認ゲートの判定に要る（書けなければ cross-review を止める）終わり方（#3959）
REVIEW_REQUIRED = (REVIEW_DEFERRED,)
# 見送りの区分（修正担当が見送るときに書く。#3959 の決定 2）: 利用者の判断が要る・範囲外として起票した・基準に当たらない
REVIEW_DEFER = "defer"
DEFER_NEEDS_USER, DEFER_FILED, DEFER_NOT_APPLICABLE = "needs_user", "filed", "not_applicable"
DEFERS = (DEFER_NEEDS_USER, DEFER_FILED, DEFER_NOT_APPLICABLE)
# 保留にしない見送りの区分
_SETTLED_DEFERS = (DEFER_FILED, DEFER_NOT_APPLICABLE)
# 指摘のジャーナルの行の欄: 修正担当が直したと返した時刻（`jsonl.now` の形）。通常の指摘を直した記録で承認ゲートの保留を解くのは、
# 保留の見送りの記録より後に直した行だけである（見送りより前の直しの再送で保留を解かない。#3959）
REVIEW_FIXED_AT = "fixed_at"
# NDF が機械で確かめて作った指摘（根拠の記述の誤り）の `by`
BY_NDF = identity.FIXED_WORDS["entrypoint"]
# 呼び手が cross-review へ渡した足すべき内容（`--findings`）の行の `by`。PR のスレッドを持たない
BY_HANDED = "handed"
# 記録の欄: レビューした PR の GitHub のリポジトリ（`review_target` の値）
REVIEW_TARGET = "github_repo"
# 終わり方ごとの、記録に残す自由記述の欄
_REVIEW_NOTES = {REVIEW_DEFERRED: "reason"}
# 前の記録と比べる欄（最初の組は MVV と指摘の状態、次の組は記録の中身）
_REVIEW_STATE = ("head", "outcome", "mvv_version", "sha256", REVIEW_DEFER)
_REVIEW_CONTENT = ("item", "reason", "text", "withheld")
# 本文の `## <名前>` の見出しと、Value のセクションの行頭の番号
_H2 = re.compile(r"^##[ \t]+(.+?)[ \t\r]*$", re.MULTILINE)
_NUMBERED = re.compile(r"^([0-9]+)\.[ \t]", re.MULTILINE)
# 項目を拾う本文のセクション
MISSION, VISION, VALUE, REDLINES = "Mission", "Vision", "Value", "必ず人の承認が要る操作"
# 根拠の記述（`- 根拠: Value 5（MVV バージョン 11）`）の始まりと、その中のバージョンの表記・項目の区切り
_CITATION = re.compile(r"\s*(?:-\s+)?根拠:(.*)")
_VERSION_MARK = "（MVV"
_CITED_VERSION = re.compile(r"（MVV バージョン ([0-9]+)(?:・スプリント MVV [0-9a-f]{8})?）")
_ITEM_SEPARATOR = re.compile(r" / |・")
# プロジェクト MVV の項目でないので突き合わせない項目（スプリント MVV の項目と、当たる項目が無いことの明記）
_SPRINT_ITEM, _NO_ITEM = "スプリント", "根拠なし"
# 根拠の記述の誤りの種類: 承認済みでないバージョン・そのバージョンに無い項目・バージョンを読めない・承認資料の見出しから外れた
# （`mvv.cite`。#3959）
CITATION_VERSION, CITATION_UNKNOWN, CITATION_FORMAT, CITATION_HEADING = "version", "unknown", "format", "heading"


class MvvError(ValueError):
    """MVV の設定・本文が読めないか壊れている・メインディレクトリを解けない。"""


def latest(decl: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """設定の現行のバージョンの記録（versions の最後）。無ければ None。"""
    versions = decl.get("versions")
    if isinstance(versions, list) and versions and isinstance(versions[-1], Mapping):
        return versions[-1]
    return None


def current_version(decl: Mapping[str, Any]) -> Optional[int]:
    """設定の現行のバージョン（versions の最後の version）。無ければ None。"""
    last = latest(decl)
    v = last.get("version") if last is not None else None
    return v if isinstance(v, int) else None


class State:
    """MVV の状態の語（承認ゲートの検査 1 の `MvvFacts.status` と同じ綴り）。"""

    APPROVED = "approved"
    MISMATCH = "mismatch"
    UNAPPROVED = "unapproved"
    ABSENT = "absent"
    UNREADABLE = "unreadable"


def status(decl: Optional[Mapping[str, Any]], body_sha256: Optional[str]) -> str:
    """設定と本文の sha256 から MVV の状態を決める（設定が無ければ absent、本文が承認の記録と違えば mismatch）。"""
    if decl is None:
        return State.ABSENT
    last = latest(decl)
    if last is None or not isinstance(last.get("sha256"), str):
        return State.UNAPPROVED
    if body_sha256 is None:
        return State.UNREADABLE
    return State.APPROVED if last["sha256"] == body_sha256 else State.MISMATCH


def identity_of(state: str, version: Optional[int] = None, sha256: Optional[str] = None, principles_sha256: str = "") -> str:
    """読んだ MVV を見分ける値。承認済みなら状態・バージョン・本文の sha256・共通原則の sha256、ほかは状態だけで決まる。

    承認済みでない MVV は共通原則をレビューに使わないので、共通原則（NDF の更新で変わる）が変わっても同じ値にする。
    """
    if state != State.APPROVED:
        return f"{state}:::"
    return f"{state}:{version}:{sha256}:{principles_sha256}"


def approved_form(decl: Optional[Mapping[str, Any]], body: bytes) -> bytes:
    """本文のバイト列を、承認の記録の sha256 と合う改行の形にして返す（合う形が無ければ元のまま）。

    `core.autocrlf`・`eol=crlf` は作業場所と Git の blob で改行だけを変えるので、どちらで承認した記録も、どちらのバイト列
    からも同じに判定する。改行のほかの違いは合う形が無いので `mismatch` のまま残る。
    """
    last = latest(decl) if decl is not None else None
    approved = last.get("sha256") if last is not None else None
    lf = body.replace(b"\r\n", b"\n")
    for form in (body, lf, lf.replace(b"\n", b"\r\n")):
        if hashlib.sha256(form).hexdigest() == approved:
            return form
    return body


def body_path(decl: Mapping[str, Any]) -> str:
    """本文のパス（リポジトリの根からの POSIX のパス）。設定の `body`（文字列でなければ既定）を設定のディレクトリから解く。

    絶対パス・`..` を含む値・空は `MvvError`。
    """
    held = decl.get("body")
    body = held if isinstance(held, str) else facts.value("ndf-files", "mvv-body", "path")
    path = PurePosixPath(body)
    if not body or path.is_absolute() or ".." in path.parts:
        raise MvvError(f"MVV の設定の body は設定のディレクトリの中の相対パスにする: {body!r}")
    return str(PurePosixPath(files.relpath("mvv")).parent / path)


def _section_items(name: str, text: str) -> list[str]:
    if name in (MISSION, VISION):
        return [name]
    if name == VALUE:
        return [f"{VALUE} {no}" for no in _NUMBERED.findall(text)]
    return list(mm.redlines(text)) if name == REDLINES else []


def items_of(body: str, principles: str) -> tuple[str, ...]:
    """MVV の本文と共通原則の本文に実在する項目（`Mission`・`Value 1`・`P1`・`C3` など）。重ねずに出た順。"""
    heads = list(_H2.finditer(body))
    ends = [h.start() for h in heads[1:]] + [len(body)]
    got = [i for h, end in zip(heads, ends, strict=True) for i in _section_items(h.group(1), body[h.end() : end])]
    return tuple(dict.fromkeys([*got, *mm.redlines(principles)]))


class Citation(NamedTuple):
    """根拠の記述を解析した結果。`cited` は引用文とバージョンの表記を除いた項目の部分、`version` は読めなければ None。"""

    cited: str
    items: tuple[str, ...]
    version: Optional[int]


def _without_quotes(text: str) -> str:
    """`「` から対応する `」`（無ければ末尾）までを除く。引用文の中の `（` や区切りを項目の区切りと読まないため。"""
    out, depth = [], 0
    for ch in text:
        if ch == "「":
            depth += 1
        if depth == 0:
            out.append(ch)
        if ch == "」" and depth:
            depth -= 1
    return "".join(out)


def parse_citation(line: str, decision: bool) -> Optional[Citation]:
    """1 行を根拠の記述として解析する。根拠の記述でなければ None。

    根拠の記述は `根拠:` で始まる（前の空白と `- ` は除く）行のうち、`MVV` を含むか、決定の見出しの下にある（`decision`）もの。
    `decision` があるので、バージョンの表記を消した決定も根拠の記述として残り、誤りになる。
    """
    found = _CITATION.match(line)
    if found is None or not (decision or "MVV" in line):
        return None
    head, mark, tail = _without_quotes(found.group(1)).partition(_VERSION_MARK)
    cited = head.strip()
    # `）` までを形に合わせる（`（MVV バージョン 11x）` を 11 と読まない）。`）` の後ろの文は読まない
    version = _CITED_VERSION.match(mark + tail)
    named = (item.strip() for item in _ITEM_SEPARATOR.split(cited))
    items = tuple(i for i in named if i != _NO_ITEM and not i.startswith(_SPRINT_ITEM))
    return Citation(cited, items, int(version.group(1)) if version is not None else None)


def _citation_error(catalog: Mapping[int, Sequence[str]], path: str, line: int, text: str, decision: bool) -> Optional[dict[str, Any]]:
    got = parse_citation(text, decision)
    if got is None:
        return None
    unknown: list[str] = []
    if got.version is None:
        kind = CITATION_FORMAT
    elif got.version not in catalog:
        kind = CITATION_VERSION
    else:
        kind = CITATION_UNKNOWN
        unknown = [i for i in got.items if i not in catalog[got.version]]
        if not unknown:
            return None
    return {"path": path, "line": line, "cited": got.cited, "kind": kind, "version": got.version, "unknown": unknown}


def citation_errors(lines: Sequence[tuple[str, int, str, bool]], catalog: Mapping[int, Sequence[str]]) -> list[dict[str, Any]]:
    """根拠の記述の誤りを、`lines` の順に返す。

    `lines` は（パス・行の番号・1 行の文・決定の見出しの下か）、`catalog` は承認済みのバージョン → その項目。
    `cited`・`unknown` は文書から取ったままの文字列なので、公開する前に呼び手が秘密の値を伏せる。
    """
    found = (_citation_error(catalog, *row) for row in lines)
    return [error for error in found if error is not None]


class Judged(NamedTuple):
    """今の MVV で判定した cross-review の指摘 1 件。`row` はジャーナルの行、`outcome` は記録する終わり方、`item` は反する MVV の項目
    （根拠の記述の誤りは None）。"""

    row: Mapping[str, Any]
    outcome: str
    item: Optional[str]
    # MVV の項目の無い通常の指摘（承認ゲートの保留を決めるためだけに記録する。`judged_findings` の `holds`）
    plain: bool = False

    @property
    def free_fields(self) -> dict[str, str]:
        """記録に残す自由記述（記録の欄の名前 → 伏せる前の値）。

        根拠の記述の誤りが引いた項目、見送りの理由、見送った足すべき内容
        （変更要求など。`BY_HANDED`）の本文のうち、文字列のもの。
        """
        held = {"item": self.row.get("cited")} if self.item is None and not self.plain else {}
        note = _REVIEW_NOTES.get(self.outcome)
        held |= {note: self.row.get(note)} if note is not None else {}
        if self.outcome == REVIEW_DEFERRED and self.row.get("by") == BY_HANDED:
            held["text"] = self.row.get("text")
        return {k: v for k, v in held.items() if isinstance(v, str)}

    @property
    def free_texts(self) -> list[str]:
        """記録に残す自由記述。呼び手が秘密などを伏せる。"""
        return list(self.free_fields.values())


def judged_findings(rows: Iterable[Mapping[str, Any]], mvv: str, *, holds: bool = False, since: Optional[str] = None) -> list[Judged]:
    """cross-review の指摘のうち、MVV `mvv`（`identity_of` の値）で判定したもの。前の MVV での判定は含まない。

    `holds` なら、MVV で判定していない通常の指摘のうち、承認ゲートの保留に関わるもの（`plain` が真）も返す。区分が
    `needs_user`・無い・知らない値の見送りと、直した時刻（`REVIEW_FIXED_AT`）が `since` より後の直した指摘である
    （`since` が None ならすべての直した指摘。前の起動で記録へ照らした直しを、起動のたびに照らし直さない。#3959）。
    """
    out = []
    for row in rows:
        if row.get("outcome") not in _REVIEW_ORDER:
            continue
        if holds and _plain_hold(row, since):
            out.append(Judged(row, row["outcome"], None, True))
            continue
        if row.get(REVIEW_JUDGED) != mvv:
            continue
        if REVIEW_ITEM in row or row.get("by") == BY_NDF:
            out.append(Judged(row, row["outcome"], row.get(REVIEW_ITEM)))
    return out


def plain_row(row: Mapping[str, Any]) -> bool:
    """MVV で判定していない通常の指摘（項目・判定が無く、NDF が作った指摘でない）か。"""
    return not (row.get(REVIEW_JUDGED) is not None or REVIEW_ITEM in row or row.get("by") == BY_NDF)


def _plain_hold(row: Mapping[str, Any], since: Optional[str]) -> bool:
    """MVV で判定していない通常の指摘で、承認ゲートの保留を作る見送りか、`since` の後に直した指摘か。"""
    if not plain_row(row):
        return False
    if row.get("outcome") == REVIEW_FIXED:
        done = row.get(REVIEW_FIXED_AT)
        return isinstance(done, str) and (since is None or internal.epoch(done) > internal.epoch(since))
    return row.get("outcome") == REVIEW_DEFERRED and defer_holds(row.get(REVIEW_DEFER))


def defer_holds(defer: Any) -> bool:
    """見送りの区分 `defer` が、承認ゲートの保留になる区分（`needs_user`・無い・知らない値）か。"""
    return defer not in _SETTLED_DEFERS


def _user_deferral(row: Optional[Mapping[str, Any]]) -> bool:
    """記録 `row` が、通常の指摘（項目の無い記録）の、利用者の判断に委ねた見送りか。"""
    return row is not None and row.get("outcome") == REVIEW_DEFERRED and defer_holds(row.get(REVIEW_DEFER)) and "item" not in row


def plain_fix_clears(seq: Sequence[Mapping[str, Any]], fixed_at: str) -> bool:
    """1 つのキーの記録の並び `seq`（記録の順）の保留を、`fixed_at` に直した通常の指摘の記録で解いてよいか。

    解けるのは通常の指摘（項目の無い記録）の、利用者の判断に委ねた見送りが最後の記録で、その見送りを記録した後に直したときだけ。
    別の状態ディレクトリが後から見送った指摘を、それより前の直しの再送では解かない。
    """
    # 自由記述を伏せて書いた直しの記録（自由記述の無い直しには付けないが、前のバージョンが付けた）は、補って書き直せるよう外して読む
    end = len(seq)
    while end and seq[end - 1].get("outcome") == REVIEW_FIXED and seq[end - 1].get("withheld"):
        end -= 1
    seq = seq[:end]
    if not seq:
        return False
    last = seq[-1]
    if not _user_deferral(last):
        return False
    return internal.epoch(str(last.get("at"))) < internal.epoch(fixed_at)


def holding_keys(seqs: Mapping[str, Sequence[Mapping[str, Any]]]) -> set[str]:
    """キー → 記録の並び（記録の順）`seqs` のうち、通常の指摘の、利用者の判断に委ねた見送りが（伏せた直しを除いて）最後の記録の
    キー。通常の指摘を直した記録で解ける保留の候補である（実際に解けるかは `plain_fix_clears` が決める）。"""
    out = set()
    for key, seq in seqs.items():
        rest = [r for r in seq if not (r.get("outcome") == REVIEW_FIXED and r.get("withheld"))]
        last = rest[-1] if rest else None
        if _user_deferral(last):
            out.add(key)
    return out


def review_entry(found: Judged, shown: Optional[Mapping[str, str]]) -> dict[str, Any]:
    """MVV の記録の、指摘ごとに違う欄。`shown` は自由記述 → 伏せた後の値で、None なら自由記述を書かずに `withheld` を置く。

    自由記述の無い指摘（直した通常の指摘など）は、伏せるものが無いので `withheld` を置かない（後で補う記録にしない）。"""
    out: dict[str, Any] = {"id": str(found.row["id"]), "outcome": found.outcome}
    if found.item is not None:
        out["item"] = found.item
    # 区分は自由記述でないので、伏せた記録にも書く
    if found.outcome == REVIEW_DEFERRED and found.row.get(REVIEW_DEFER) in DEFERS:
        out[REVIEW_DEFER] = found.row[REVIEW_DEFER]
    if shown is None:
        return out | ({"withheld": True} if found.free_fields else {})
    return out | {k: shown[v] for k, v in found.free_fields.items()}


def one_per_key(entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """同じキーの記録を、人の判断が要る終わり方を優先して 1 件にする（同じ終わり方なら後の記録）。"""
    out: dict[str, dict[str, Any]] = {}
    for e in entries:
        held = out.get(e["key"])
        if held is None or _REVIEW_ORDER.index(e["outcome"]) >= _REVIEW_ORDER.index(held["outcome"]):
            out[e["key"]] = e
    return list(out.values())


def review_recorded(last: Optional[Mapping[str, Any]], entry: Mapping[str, Any]) -> bool:
    """同じキーの最後の記録 `last` があるので、`entry` を書かなくてよいか。

    伏せた記録は、伏せずに書いた同じ状態の記録があれば書かない。伏せた記録の後の、伏せない記録は書く。
    """
    if last is None:
        return False
    keys = _REVIEW_STATE if entry.get("withheld") and not last.get("withheld") else _REVIEW_STATE + _REVIEW_CONTENT
    return all(last.get(k) == entry.get(k) for k in keys)


def review_target(slug: str) -> str:
    """記録の `github_repo` の値（GitHub の `<所有者>/<リポジトリ>`。大文字と小文字を区別しない名前なので小文字にそろえる）。"""
    return slug.casefold()
