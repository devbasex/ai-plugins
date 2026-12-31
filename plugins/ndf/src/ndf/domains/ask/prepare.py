"""質問を人へ出す前に、対象・資料・根拠を実物で確かめ、残す形に組む（#7587）。`ndf ask open`・`ndf ask forward`・`ndf ask revise` が同じ検査を通す。

直す所は例外にせず、全部をまとめて返す。どの 1 件にも、項目の場所・書かれたもの・理由・書き直し方を付ける。
`ndf supervisor` と `ndf run` が組む質問は、止めると工程が止まるのでここを通さない。
"""

from __future__ import annotations

import os
import re
from collections.abc import Collection, Iterator, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from ndf.contracts import limits
from ndf.domains.ask import approval_proof, beginner_exit, brief, files, first_read, materials, other_target, shape, verify, window_kind
from ndf.domains.ask.evidence import MAX_CHARS
from ndf.domains.ask.summary import BACKGROUND, BLOCKED, HAPPENS_NEXT, MATERIALS, SUBJECT, TARGET, is_approval, is_headed

LIMIT = "ask.shown"
UNLISTED, OVERFLOW = "unlisted", "overflow"  # 誤りの種類
_ANY_ID = "0" * 32  # 量を測るときの ID。どの ID も同じ長さになる
_ANY_REVISION = 99  # 量を測るときの直しの回数。直すたびに依頼の ID の行が伸びて切れないよう、2 桁で測る
# 量を測るときの初見の確かめの結果。確かめるのは測った後なので、一番長い「確かめていない」マーカーが付くとして測る
_ANY_FIRST_READ = first_read.longest_kept()
_URL = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
_URL_END = ".,;:!?)'"
_FILE = re.compile(r"(?<![A-Za-z0-9_./-])[A-Za-z0-9_.-][A-Za-z0-9_./-]*\.[A-Za-z0-9]+")
_WAYS = "行の範囲（<パス>:<始め>-<終わり>）で絞る、push して kind を github にする、共有文書に置いて kind を url にする、のどれかにする"


class Prepared(NamedTuple):
    """残す形の質問と、直す所の並び。直す所があるときの質問は、出さない。"""

    question: dict[str, Any]
    problems: list[dict[str, str]]


def prepared(given: Mapping[str, Any], cwd: Path, kept: Mapping[str, Any], as_is: Collection[str] = ()) -> Prepared:
    """形の正しい質問か検証リクエスト `given` を確かめる。`kept` は、`given` が直す元の質問（`open` では空）。
    `as_is` は、残した形のまま渡し、確かめ直さない根拠と資料の場所（`materials/0` など。`revise` で今あるものを替えないため）。

    返す質問は `given` の項目だけを持ち、定義したシークレットの値を伏せてある。"""
    question, problems = _with_sources_read(given, cwd, kept, as_is)
    listed = [(name, m) for name, m in _subjects(given) if name not in as_is]
    places = [*listed, *_pushed_files(given, as_is, {row["name"] for row in problems})]
    found = materials.checked(places, cwd)
    problems = [*problems, *found.problems, *_problems_together({**kept, **given}, cwd)]
    if problems:
        return Prepared(question, problems)
    checked = dict(zip((name for name, _ in places), found.materials, strict=True))
    question = materials.redacted(_with_checked(question, checked))
    return Prepared(question, _overflows({**kept, **question}, cwd))


def _with_sources_read(
    given: Mapping[str, Any], cwd: Path, kept: Mapping[str, Any], as_is: Collection[str]
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """検証リクエストなら別のリポジトリの対象を、質問なら根拠の抜粋を、実物から読んで残す形にしたものと、読めなかった所の誤り。"""
    if verify.is_request(given):
        return _with_other_target(given, cwd)
    if "evidence" not in given and "evidence" in kept:  # 根拠に触らない直し
        return dict(given), []
    # 対象と資料から組む根拠は、見せるときに足す（`brief`）
    return shape.with_excerpts({"evidence": [], **given}, cwd, as_is)


def _with_other_target(given: Mapping[str, Any], cwd: Path) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """別のリポジトリの Issue か PR を対象にした検証リクエストの、対象を残す形にしたものと、その誤り。ほかの対象はそのまま返す。"""
    if TARGET not in given or verify.FOR not in given[TARGET]:
        return dict(given), []
    target, problems = other_target.resolved(given[TARGET], cwd)
    return {**given, TARGET: target}, problems


def _pushed_files(given: Mapping[str, Any], as_is: Collection[str], unread: Collection[str]) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """読めた根拠のファイルを、push 済みかを確かめる資料の形にしたものと、その場所。"""
    for i, ref in enumerate(_rows(given, "evidence")):
        name = _evidence_place(i)
        if ref["kind"] == "file" and f"evidence/{i}" not in as_is and name not in unread:
            yield name, {"kind": "github", "place": ref["ref"], "title": name}


def _evidence_place(i: int) -> str:
    return f"evidence/{i}/ref"


def _with_checked(question: Mapping[str, Any], checked: Mapping[str, Any]) -> dict[str, Any]:
    """確かめた結果 `checked`（場所ごと）を、対象と資料には残す形で、根拠には URL だけ入れた質問。"""
    out = dict(question)
    if TARGET in checked:
        out[TARGET] = checked[TARGET]
    if MATERIALS in question:
        out[MATERIALS] = [checked[name] if (name := f"{MATERIALS}/{i}") in checked else m for i, m in enumerate(question[MATERIALS])]
    if "evidence" in question:
        out["evidence"] = [
            {**row, "url": checked[name]["url"]} if (name := _evidence_place(i)) in checked else row
            for i, row in enumerate(question["evidence"])
        ]
    return out


def _rows(given: Mapping[str, Any], name: str) -> list[Any]:
    """省ける並びの項目。無ければ空。"""
    return given[name] if name in given else []


def _subjects(given: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """項目の名前と、対象と資料。検証リクエストの対象は Issue の番号なので、資料として確かめない。"""
    target = [] if verify.is_request(given) or TARGET not in given else [(TARGET, given[TARGET])]
    return [*target, *((f"{MATERIALS}/{i}", m) for i, m in enumerate(_rows(given, MATERIALS)))]


def _problems_together(given: Mapping[str, Any], cwd: Path) -> list[dict[str, str]]:
    """項目どうしを合わせて分かる誤り: 根拠が 1 つも無い・承認の文に挙げたものが、対象と資料と根拠に無い。"""
    if verify.is_request(given):
        return []
    out = []
    if not _rows(given, "evidence") and all(m["kind"] == "url" for _, m in _subjects(given)):
        reason = "根拠を 1 つ以上挙げる。対象か資料に、kind が github か inline のものを挙げてもよい"
        out.append({"kind": shape.MISSING, "name": "evidence", "reason": reason})
    return [*out, *_unlisted(given, cwd)] if is_approval(given) else out


def _unlisted(given: Mapping[str, Any], cwd: Path) -> list[dict[str, str]]:
    """承認の依頼の文に挙げたのに、対象・資料・根拠のどれにも無いファイルか URL。読む人が、承認するものを開けないためである。"""
    places = [m["place"] for _, m in _subjects(given)] + [ref["ref"] for ref in _rows(given, "evidence")]
    rewrite = "対象（target）か資料（materials）に入れる"
    return [
        {
            "kind": UNLISTED,
            "name": name,
            "found": found,
            "reason": "承認の文に挙げたのに、対象・資料・根拠のどれにも無い",
            "rewrite": rewrite,
        }
        for name, text in _approval_texts(given)
        for found in dict.fromkeys(_places_in(text, cwd))
        if not any(found in place for place in places)
    ]


def _approval_texts(given: Mapping[str, Any]) -> Iterator[tuple[str, str]]:
    """何を承認するかを書く文と、その項目の場所。"""
    names = ("question", *(SUBJECT if is_headed(given) else (BACKGROUND, BLOCKED)), HAPPENS_NEXT)
    yield from ((name, given[name]) for name in names if name in given)
    yield from ((f"findings/{i}", text) for i, text in enumerate(given["findings"]))
    yield from ((f"options/{i}/changes", option["changes"]) for i, option in enumerate(given["options"]))


def _places_in(text: str, cwd: Path) -> Iterator[str]:
    """文の中の URL と、打った所から読めるファイルのパス。無いパスは、ファイルの名前かを決められないので数えない。"""
    for url in _URL.findall(text):
        yield url.rstrip(_URL_END)
    yield from (path for path in _FILE.findall(_URL.sub(" ", text)) if (cwd / path).is_file())


def _overflows(question: Mapping[str, Any], cwd: Path) -> list[dict[str, str]]:
    """今のフロントが読む項目へ写すと、フロントが黙って切る所。人へ見せる文（利用者の段階に合わせた文）で測る。"""
    given = {**question, "id": _ANY_ID, files.FIRST_READ: _ANY_FIRST_READ}
    words = beginner_exit.Exit("ask", cwd, os.environ, ruby=window_kind.kind_of(os.environ) == window_kind.SCREEN)
    top, chars = int(limits.value(LIMIT, "count")), int(limits.value(LIMIT, MAX_CHARS))
    if verify.is_request(given):
        stored = {**verify.stored(given), "id": _ANY_ID, files.REVISION: _ANY_REVISION, "repo": str(cwd)}
        request = brief.projected(beginner_exit.shown_question(words.question(stored)), words.text)["request"]
        sizes = {
            name: brief.text_units(text) for name, text in request.items() if isinstance(text, str) and name != approval_proof.CONDITION
        }
        return [_overflow(name, f"{size} 字", f"{chars} 字") for name, size in sizes.items() if size > chars]
    shown = brief.projected(beginner_exit.shown_question(words.question(given)), words.text)
    return [_overflow(name, f"{n} 件", f"{top} 件") for name in ("findings", "evidence") if (n := len(shown[name])) > top]


def _overflow(name: str, size: str, top: str) -> dict[str, str]:
    reason = f"対象と資料を入れて見せると {size} になり、フロントで切れる（上限は {top}）"
    return {"kind": OVERFLOW, "name": name, "found": size, "reason": reason, "rewrite": f"文か資料を減らす。全文を載せる資料は、{_WAYS}"}
