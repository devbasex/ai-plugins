"""2 ラウンド目以降の線引きと起票の判断（#3780。純粋な関数）。

指摘を、修正へ進めるものと直さずに残すもの（指摘の行の `parked`）に分ける。行へ書くのは `journal.FindingJournal.sort` である。
残した指摘のうち起票するもの、起票の題と本文、同じ指摘を扱う Issue の見分け、起票の記録の形もここが持つ。起票は `leftover` が行う。
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Callable, Collection, Mapping, Sequence
from enum import StrEnum
from typing import Any, NamedTuple, Optional

from markdown_it import MarkdownIt

from ndf import identity as ndf_identity
from ndf.domains.crossreview import criteria_decide
from ndf.domains.records import mvv_decide

# 直さずに残す指摘の行の欄。修正担当へ渡さず、次のラウンドを始める理由にも数えない
PARKED = "parked"
# 残すと決めたときに照らした出し直しに、行があったかの記録（結果の `decisions` の理由に使う）。行の `line` は初出時の位置が残る
# ことがあるので、理由の元にしない
PARKED_ON_LINE = "parked_on_line"
# 指摘の場所の帰属（`changes.attribution`。#4850 の決定 8）
FROM_PR, FROM_BASE, FROM_UNKNOWN = "pr", "base", "unknown"
# 帰属で残した指摘の行の欄と、残した理由の文
PARKED_MERGED = "parked_merged"
PARKED_BASE = "マージ先の変更への指摘"
PARKED_UNKNOWN = "マージ先の変更か判定できない"
# 状態ファイルのキー。前の実行の記録のコメントから引き継いだ、直さずに残した指摘の起票の URL の並び。記録の本文は伏せてあり、
# 伏せる値は実行する環境で変わるので、本文でなく Issue の目印で指摘と照らす
CARRIED_URLS = "issue_carried_urls"
# 指摘の行番号が、その位置の基準のコミットの PR の差分に載らないことの記録。行番号は起票の場所に使うので行に残し、投稿の位置
# （`location`）だけをファイルにする
OFF_DIFF = "off_diff"
# 表現だけの指摘に当たる重さの表の行の名前（`review-severity.json` の `rules`）
WORDING_RULE = "wording"
# 起票の題にする本文の先頭の字数
TITLE_CHARS = 80
_ENTRY = ndf_identity.FIXED_WORDS["entrypoint"]
# 起票の記録のコメントの先頭の目印と、記録の中身を埋める最後の行の前
RECORD_MARK = f"<!-- {_ENTRY}:cross-review-leftover-record -->"
_ENTRIES_MARK = f"<!-- {_ENTRY}:cross-review-leftover-entries "
# 論点の Issue の本文の最後の行（論点は重さの表の `topics` の値）
_TOPIC_MARK = re.compile(rf"<!-- {_ENTRY}:cross-review-topic (?P<topic>[a-z_]+) -->")
# 指摘の目印の行（`issue_mark` の形）
_FINDING_MARK = re.compile(rf"<!-- {_ENTRY}:cross-review-leftover (?P<ident>[0-9a-f]{{12}}) -->")
# 起票の記録の項目の、論点の Issue への追記を始めたことを示す欄と、追記が成功したことを示す欄
APPENDING, APPENDED = "appending", "appended"
# 起票の記録の JSON で、識別値でないキー（Redmine で起票した利用者の ID の並び）
ACCOUNTS_KEY = "ticket_account_ids"
# 起票の記録に書く識別値（`identity`）と時刻（GitHub の ISO 8601）の形
_IDENT = re.compile(r"[0-9a-f]{12}")
_AT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})")
# Redmine のチケットの参照の形
_REDMINE_REF = re.compile(r"redmine#[1-9][0-9]*")
# 記録のコメントに載せ、読み戻す起票の URL の形（認証情報・クエリ・断片を持たない）
_ISSUE_URL = re.compile(r"https://github\.com/(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/issues/[1-9][0-9]*")
# 本文の先頭の `<名前>:<行>`
_LOCATION = re.compile(r"^\s*`?([\w./-]+):(\d+)")


class Touched(NamedTuple):
    """線引きの起点の後に変わったファイルと、足した行・書き換えた行の番号（行を消しただけの箇所は前後の行）。`commentable` は
    今の PR の差分に載る head の側の行の番号（行コメントを付けられる行）。"""

    files: frozenset[str] = frozenset()
    lines: Mapping[str, frozenset[int]] = {}
    commentable: Mapping[str, frozenset[int]] = {}


def normalized(text: str) -> str:
    """空白をまとめ、大文字小文字をそろえた本文の全体。"""
    return " ".join(text.split()).casefold()


def finding_kinds(row: Mapping[str, Any]) -> frozenset[str]:
    """指摘の種類（行の `protect`・行の `tracks`（相手役が書く）・判定役の確認の `tracks` の和）。"""
    check = row.get(criteria_decide.CHECK)
    found: list[str] = []
    for kinds in (row.get(criteria_decide.PROTECT), row.get("tracks"), check.get("tracks") if isinstance(check, Mapping) else None):
        if isinstance(kinds, (list, tuple)):
            found += kinds
    return frozenset(found)


def _path(row: Mapping[str, Any]) -> str | None:
    """指摘の `path`（`plain_path` の形）。無ければ None。"""
    path = row.get("path")
    return criteria_decide.plain_path(path) if isinstance(path, str) else None


def location(finding: Mapping[str, Any]) -> tuple[Optional[str], Optional[int]]:
    """指摘を投稿する位置のファイルのパスと行（分からなければ None）。相手役が返した `path`・`line` を先に使う。`OFF_DIFF` を
    持つ指摘は行を返さない。"""
    off = bool(finding.get(OFF_DIFF))
    given = finding.get("path")
    if isinstance(given, str) and given.strip():
        line = finding.get("line")
        return given.strip(), line if not off and type(line) is int and line > 0 else None
    section = finding.get("section")
    path = section.split("#", 1)[0] if isinstance(section, str) and section else None
    if not path:
        return None, None
    text = finding.get("text")
    found = _LOCATION.match(text) if isinstance(text, str) else None
    if off or found is None:
        return path, None
    named = found.group(1)
    same = named == path or path.endswith("/" + named)
    return path, int(found.group(2)) if same else None


def on_touched_line(row: Mapping[str, Any], touched: Touched) -> bool:
    """指摘の位置が、変えた行を指すか。"""
    path = _path(row)
    return path in touched.lines and row.get("line") in touched.lines[path]


def on_commentable_line(row: Mapping[str, Any], touched: Touched) -> bool:
    """指摘の位置が、PR の差分に載る行（行コメントを付けられる行）を指すか。"""
    path = _path(row)
    return path in touched.commentable and row.get("line") in touched.commentable[path]


def proceeds(row: Mapping[str, Any], touched: Touched, *, returned: bool = False, unconfirmed: bool = False) -> bool:
    """指摘の行 `row` を直さずに残さないか（真なら `parked` を付けない）。`returned` は直した後にもう一度出た指摘、
    `unconfirmed` は判定役へ渡して有効な回答の無かった指摘。minor・nit も真だが、重要度で修正担当へは渡らない。"""
    if row.get("by") == mvv_decide.BY_NDF or row.get("round") == 0 or returned:
        return True
    # 残すのは収束の妨げになる重さのうち最も軽いもの（major）だけ
    if criteria_decide.severity_of(row.get("severity")) != criteria_decide.at_least_blocking(None):
        return True
    path, line = _path(row), row.get("line")
    if on_touched_line(row, touched):
        return True
    if finding_kinds(row) & set(criteria_decide.protect_kinds()):
        return True
    if line is None and (path is None or path in touched.files):
        return True
    return unconfirmed


# --- 起票（#3780） -----------------------------------------------------------------------


class Filed(StrEnum):
    """起票の結果を書く指摘の行の欄。"""

    URL = "issue"
    ERROR = "issue_error"
    # 別の保存先から引き継いだ、まだ指す Issue を確かめていない URL
    PRIOR = "prior_issue"
    # 起票しない行を引き継いだ URL と照らし、その指摘の Issue が無かったときの、指摘と URL の組の値
    CHECKED = "issue_checked"


class Listed(NamedTuple):
    """検索か一覧で読んだ Issue（`is_pull` は Pull Request。`author_id` は作者のアカウント ID で、無ければ 0。`open` は開いている
    Issue か。読めないときは偽で、寄せ先にしない。`project_id` は Redmine のチケットのプロジェクトの ID で、GitHub は 0）。"""

    url: str
    body: str
    author: str
    association: str
    created_at: str
    is_pull: bool
    author_id: int = 0
    open: bool = False
    project_id: int = 0


def issue_url(value: object, repo: Optional[str] = None) -> Optional[str]:
    """`value` が正規の形の Issue の URL ならその値、違えば None。`repo`（`<所有者>/<リポジトリ>`）を渡せば、そのリポジトリの
    Issue だけを通す。記録のコメントの一覧は伏せ字を当てずに URL を載せるので、書く側と読む側の両方がこれを通す。
    Redmine のチケットの参照 `redmine#<番号>`（GitHub に書いてよい形。#5418）も通す。"""
    if isinstance(value, str) and _REDMINE_REF.fullmatch(value):
        return value
    found = _ISSUE_URL.fullmatch(value) if isinstance(value, str) else None
    if found is None or (repo and found.group("repo").casefold() != repo.casefold()):
        return None
    return found.group(0)


def not_blocking(row: Mapping[str, Any]) -> bool:
    """指摘の重さが、収束を止めない重さか（分からない重さは止める側に倒す）。"""
    return not criteria_decide.blocking(criteria_decide.severity_of(row.get("severity")))


def files_issue(row: Mapping[str, Any]) -> bool:
    """起票してよい種類を持ち、表現だけの指摘（表の行 `wording`）でも閉じた指摘（`closed`）でもないか。重さの条件は
    `leftover.candidates` が持つ（ここは候補に入った後の行の種類だけを見る）。"""
    if row.get("rule") == WORDING_RULE or row.get("closed") is True:
        return False
    return bool(finding_kinds(row) & set(criteria_decide.filed_kinds()))


def identity(origin_pr: int, text: str) -> str:
    """指摘を見分ける値（元の PR の番号と本文の全体の SHA-256 の先頭 12 字）。"""
    return hashlib.sha256(f"{origin_pr}\n{normalized(text)}".encode()).hexdigest()[:12]


def issue_mark(ident: str) -> str:
    """起票する Issue の本文の最後に置く目印の行。"""
    return f"<!-- {_ENTRY}:cross-review-leftover {ident} -->"


def _split_lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _fenced(part: str) -> str:
    """閉じていないコードブロックを閉じる（後ろの欄と PR の URL がコードの中に入らないようにする）。"""
    # 後ろに足した行まで囲みが続くかで見分ける
    end = len(_split_lines(part)) + 1
    for token in MarkdownIt().parse(f"{part}\n\nx"):
        if token.type == "fence" and token.level == 0 and token.map and token.map[1] > end:
            return f"{part}\n{token.markup}"
    return part


def _sections(text: str, impact: str, place: str) -> list[str]:
    """1 件の指摘の本文の欄（指摘の本文・起きること・場所。空の欄は足さない）。`text`・`impact`・`place` は全文に伏せ字を当てた後の値。"""
    parts = [_fenced(text.strip())]
    return parts + [f"## {head}\n\n{_fenced(value.strip())}" for head, value in (("起きること", impact), ("場所", place)) if value.strip()]


def _pull_requests(pr_urls: Sequence[str]) -> str:
    return "## Pull Request\n\n" + "\n".join(f"- {url}" for url in pr_urls)


def issue_parts(text: str, impact: str, place: str, pr_urls: Sequence[str]) -> tuple[str, str]:
    """起票の題と、目印（`issue_mark`）を除く本文。`text`・`impact`・`place` は全文に伏せ字を当てた後の値で、ここでは切り出すだけで伏せない
    （伏せる前に切り出すと、途中で切れた秘密が秘密の形に当たらず公開される）。"""
    title = " ".join(text.split())[:TITLE_CHARS]
    return title, "\n\n".join([*_sections(text, impact, place), _pull_requests(pr_urls)]) + "\n"


# --- 論点の Issue（#5271。後へ回した指摘を論点ごとに開いている Issue 1 件へ寄せる） -------------------


def topic_mark(topic: str) -> str:
    """論点の Issue の本文（Redmine は説明）の最後の行に置く、論点の目印。"""
    return f"<!-- {_ENTRY}:cross-review-topic {topic} -->"


def topic_marks(topic: str, idents: Sequence[str]) -> str:
    """論点の Issue の本文の末尾に置く、指摘の目印の行の並びと論点の目印の行。"""
    return "\n".join([*(issue_mark(ident) for ident in idents), topic_mark(topic)])


def is_topic_issue(listed: Listed) -> bool:
    """本文の最後の行が論点の目印の Issue か（論点は問わない）。"""
    return _TOPIC_MARK.fullmatch(_final_line(listed.body)) is not None


def final_ident(body: str) -> Optional[str]:
    """本文の最後の行が指摘の目印なら、その識別値。違えば None。"""
    found = _FINDING_MARK.fullmatch(_final_line(body))
    return found.group("ident") if found else None


def _issue_number_of(url: str) -> int:
    """Issue の URL（`.../issues/<n>`）かチケットの参照（`redmine#<n>`）の番号。読めなければ大きな値（最後に回す）。"""
    tail = re.search(r"(\d+)$", url)
    return int(tail.group(1)) if tail else sys.maxsize


def topic_target(listed: Sequence[Listed], topic: str, owners: Collection[int], belongs: Callable[[Listed], bool]) -> Optional[Listed]:
    """指摘を寄せる論点の Issue。起票先に属し（`belongs`）・開いていて・作者が起票に使うアカウント（`owners` の ID）で・本文の最後の行が
    この論点の目印である Issue のうち、番号が最も小さいもの。無ければ None。信用は `trusted` と同じ ID の一致で見る（リポジトリの権限で
    通すと、別の作者が管理する Issue へ追記する）。"""
    mark = topic_mark(topic)
    found = [
        item
        for item in listed
        if not item.is_pull and item.open and trusted(item.author_id, 0, owners) and belongs(item) and _final_line(item.body) == mark
    ]
    return min(found, key=lambda item: _issue_number_of(item.url), default=None)


def matches_topic_creation(listed: Listed, ident: str, origin_pr: int) -> bool:
    """論点の Issue の本文が、この指摘を作成に使ったものか。最後の行が論点の目印で、その直前に続く指摘の目印の行の中に `ident` の目印があり、
    引用とコードブロックの外に元の PR の URL がある。指摘ごとの Issue（最後の行が指摘の目印）には当たらない。"""
    lines = [line.strip() for line in _split_lines(listed.body)]
    while lines and not lines[-1]:
        lines.pop()
    if listed.is_pull or not lines or _TOPIC_MARK.fullmatch(lines[-1]) is None:
        return False
    marks: list[str] = []
    for line in reversed(lines[:-1]):
        if not line.startswith(f"<!-- {_ENTRY}:cross-review-leftover "):
            break
        marks.append(line)
    if issue_mark(ident) not in marks:
        return False
    prose = _prose(listed.body)
    return _mark_line(prose, ident) and _names_pr(prose, origin_pr)


def topic_issue_parts(
    topic: str, entries: Sequence[tuple[str, str, str]], pr_urls: Sequence[str], idents: Sequence[str]
) -> tuple[str, str]:
    """論点の Issue の題と本文。`entries` は指摘ごとの（本文・起きること・場所）で、全文に伏せ字を当てた後の値。本文の末尾は
    指摘の目印（`issue_mark`）の行の並び、最後の行が論点の目印。"""
    body = "\n\n---\n\n".join("\n\n".join(_sections(*entry)) for entry in entries)
    return (
        f"cross-review の後へ回した指摘: {topic}",
        f"{body}\n\n{_pull_requests(pr_urls)}\n\n{topic_marks(topic, idents)}\n",
    )


def append_body(text: str, impact: str, place: str, pr_urls: Sequence[str], ident: str) -> str:
    """論点の Issue へ足すコメント（Redmine は注記）の本文。最後の行が指摘の目印。"""
    return f"{issue_parts(text, impact, place, pr_urls)[1]}\n{issue_mark(ident)}\n"


def trusted(author_id: int, me: int, account_ids: Collection[int]) -> bool:
    """起票の記録と Issue の作者が、実行しているアカウントか、前に起票に使ったアカウントか。login は手放すと別の
    アカウントが取得できるので、アカウント ID で照らす（ID が無い 0 は当たらない）。ほかの作者は、呼び手が対象リポジトリの
    権限で確かめる（`GitHub.trusts`）。"""
    return author_id > 0 and (author_id == me or author_id in account_ids)


def _prose(text: str) -> str:
    """引用とコードブロックを除いた本文。"""
    lines = _split_lines(text)
    quoted: set[int] = set()
    for token in MarkdownIt().parse("\n".join(lines)):
        if token.type in ("blockquote_open", "fence", "code_block") and token.map:
            quoted.update(range(*token.map))
    return "\n".join(line for n, line in enumerate(lines) if n not in quoted)


def _names_pr(prose: str, pr: int) -> bool:
    """引用とコードブロックを除いた本文 `prose` に、PR の URL があるか。"""
    return re.search(rf"/pull/{int(pr)}(?!\d)", prose) is not None


def _mark_line(prose: str, ident: str) -> bool:
    """引用とコードブロックを除いた本文 `prose` に、目印だけの行があるか。"""
    mark = issue_mark(ident)
    return any(line.strip() == mark for line in _split_lines(prose))


def _final_line(body: str) -> str:
    """空でない最後の行。"""
    return next((line.strip() for line in reversed(_split_lines(body)) if line.strip()), "")


def matches_finding(listed: Listed, ident: str, origin_pr: int) -> bool:
    """検索か一覧で読んだ Issue がこの指摘を扱うものか。目印が最後の行で、引用とコードブロックの外に元の PR の URL がある。
    目印を含むだけの Issue は使わない。指摘の本文は比べない（伏せ字の結果は実行する環境で変わる。本文は目印の識別値が表す）。
    URL は伏せ字が変えない末尾の `/pull/<番号>` で見る。"""
    if listed.is_pull or _final_line(listed.body) != issue_mark(ident):
        return False
    return _names_pr(_prose(listed.body), origin_pr)


def issue_prs(body: str) -> tuple[int, ...]:
    """引用とコードブロックを除いた本文にある PR の URL の番号。"""
    return tuple(dict.fromkeys(int(n) for n in re.findall(r"/pull/(\d+)", _prose(body))))


def _has_mark(body: str, ident: str) -> bool:
    """引用とコードブロックの外に、目印だけの行があるか。目印の文字列を含まない本文は解析しない。"""
    return issue_mark(ident) in body and _mark_line(_prose(body), ident)


def names_finding(listed: Listed, ident: str, text: str, prs_of: Callable[[str], Sequence[int]] = issue_prs) -> bool:
    """起票の記録か引き継ぎの URL の Issue が、この指摘のものか。起票の後に本文へ書き足されることがあるので、目印の位置は問わない。
    引用かコードブロックに転載した目印は数えない。

    目印は、今の識別値 `ident` か、本文の PR の URL の番号（起票時の元の PR）と指摘の本文 `text` の識別値を受ける。PR を
    巻き直して別の保存先から始めると元の番号が変わり、`ident` は巻き直し前に起票した Issue の目印と違うためである。
    本文の PR の番号の抽出（`prs_of`）は `ident` の目印が無いときだけする。"""
    if listed.is_pull:
        return False
    if _has_mark(listed.body, ident):
        return True
    return any(_has_mark(listed.body, identity(pr, text)) for pr in prs_of(listed.body))


def _issue_number(url: str, issues_url: str) -> Optional[int]:
    """`issues_url`（このリポジトリの Issue の URL の番号より前）で始まる Issue の URL の番号。違えば None。"""
    head, tail = url[: len(issues_url)], url[len(issues_url) :]
    return int(tail) if head.lower() == issues_url.lower() and tail.isdecimal() else None


def record_body(entries: Mapping[str, Mapping[str, Any]], issues_url: str, accounts: Sequence[int] = ()) -> str:
    """起票の記録のコメントの本文（識別値ごとの試みた時刻 `at` と Issue の番号 `number`。論点の Issue へ追記した指摘は、論点の Issue の
    番号 `topic` と、追記を始めたことを示す `appending`・追記が成功したことを示す `appended`）。

    伏せ字には通さない。通すと、手元のアカウント名が `number` や番号と同じ数字のときにキーや値が置き換わり、読み戻せない。
    代わりに、固定の文とキーに、形を確かめた識別値・時刻・番号・真偽値だけを足して組む（形の違う値は書かない）。URL は番号にする。
    `accounts`（Redmine で起票した利用者の ID）があれば、`ACCOUNTS_KEY` の並びで足す。"""
    stored: dict[str, Any] = {}
    for ident, entry in entries.items():
        if not _IDENT.fullmatch(ident):
            continue
        stored[ident] = {}
        if "at" in entry and _AT.fullmatch(entry["at"]):
            stored[ident]["at"] = entry["at"]
        for key, field in (("number", "url"), ("topic", "topic")):
            number = _issue_number(entry[field], issues_url) if field in entry else None
            if number is not None:
                stored[ident][key] = number
        stored[ident] |= {mark: True for mark in (APPENDING, APPENDED) if entry.get(mark) is True}
    if accounts:
        stored[ACCOUNTS_KEY] = [int(a) for a in accounts if type(a) is int and a > 0]
    note = "cross-review が起票を試みた指摘の記録（同じ指摘を 2 件起票しないために読む。書き換えない）。"
    return f"{RECORD_MARK}\n{note}\n\n{_ENTRIES_MARK}{json.dumps(stored, sort_keys=True)} -->"


def _entry(stored: Mapping[str, Any], issues_url: str) -> dict[str, Any]:
    entry: dict[str, Any] = {}
    if isinstance(stored.get("at"), str):
        entry["at"] = stored["at"]
    for key, field in (("number", "url"), ("topic", "topic")):
        number = stored.get(key)
        if type(number) is int and number > 0:
            entry[field] = f"{issues_url}{number}"
    entry |= {mark: True for mark in (APPENDING, APPENDED) if stored.get(mark) is True}
    return entry


def _record_doc(body: str) -> dict[str, Any]:
    last = _final_line(body)
    if not (last.startswith(_ENTRIES_MARK) and last.endswith(" -->")):
        return {}
    try:
        raw = json.loads(last[len(_ENTRIES_MARK) : -len(" -->")])
    except ValueError:
        return {}
    return raw if isinstance(raw, dict) else {}


def record_entries(body: str, issues_url: str) -> dict[str, dict[str, Any]]:
    """起票の記録の本文から、識別値ごとの `at` と `url`（番号から組む。どちらも無いことがある）を読む。読めなければ空。"""
    return {ident: _entry(stored, issues_url) for ident, stored in _record_doc(body).items() if isinstance(stored, dict)}


def record_accounts(body: str) -> list[int]:
    """起票の記録の本文が持つ、起票に使った Redmine の利用者の ID（無ければ空）。"""
    found = _record_doc(body).get(ACCOUNTS_KEY)
    return [a for a in found if type(a) is int and a > 0] if isinstance(found, list) else []


# --- 結果への載せ方（#3780） -------------------------------------------------------------


def _left(row: Mapping[str, Any]) -> bool:
    """直さずに残して未解決の指摘か。"""
    return bool(row.get(PARKED)) and row.get("outcome") == mvv_decide.REVIEW_UNRESOLVED


def result_fields(row: Mapping[str, Any], comment_url: Optional[str]) -> dict[str, str]:
    """結果の `items` に足す残し方（`disposition` と `url`。残していない指摘は空）。起票できていなければ記録のコメント
    `comment_url` を指し、それも書けていなければ `url` を足さない。"""
    if not _left(row):
        return {}
    if url := row.get(Filed.URL):
        return {"disposition": "issue", "url": url}
    return {"disposition": "comment", **({"url": comment_url} if comment_url else {})}


def summary_line(rows: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """要約に足す残した指摘の数（無ければ None）。"""
    left = [r for r in rows if _left(r)]
    if not left:
        return None
    return f"残した指摘 {len(left)}（起票 {sum(1 for r in left if r.get(Filed.URL))}）"


def _parked_reason(row: Mapping[str, Any]) -> str:
    """残した理由の文。帰属で残した指摘はその理由（`PARKED_MERGED`）、ほかは照らした位置の記録（`PARKED_ON_LINE`）で選ぶ。"""
    if merged := row.get(PARKED_MERGED):
        return str(merged)
    on_line = row.get(PARKED_ON_LINE)
    if on_line is None:
        # 照らした位置の記録が無い行は、行とファイルのどちらで確かめたかを言わない
        return "2 ラウンド目以降の線引きで残した major（照らした位置の記録が無い）"
    if on_line:
        return "2 ラウンド目以降の、変えていない行への major"
    # 照らした出し直しに行が無いので、指したファイルが変わっていないことだけを確かめた（`proceeds`）
    return "2 ラウンド目以降の、行を特定していない major（指したファイルは変えていない）"


def decisions(rows: Sequence[Mapping[str, Any]], comment_url: Optional[str]) -> list[dict[str, str]]:
    """プロジェクト MVV に反する残した指摘を、承認する人が確かめる判断にする。"""
    out = []
    for row in rows:
        item = row.get(mvv_decide.REVIEW_ITEM)
        if not _left(row) or not item:
            continue
        where = result_fields(row, comment_url)
        out.append(
            {
                "decision": f"指摘 {row.get('id')} は {item} に反するが、直さずに残した",
                "basis": f"{_parked_reason(row)}（{where['url'] if 'url' in where else '記録のコメントを書けていない'}）",
            }
        )
    return out
