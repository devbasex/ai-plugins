"""版上げに含まれる PR の残った確認を、同じ機会に済ませられる小さな Issue（「v<バージョン> の確認: <機会>」）に分けて起票する（#6453・#7065）。

- 版上げの PR を作ったとき（`gather_into`）: 含む PR の本文が `Refs #<番号>` で指す、条件待ち（ラベル `ndf: waiting`）の開いた Issue の
  うち、残りの条件が確認（`check:`・`human:`）だけのものから、チェックの無い行を集め、機会（`_occasion`）ごとに 1 つの Issue を起票する。
  `check:` は環境ごと（改善の測り直しは日を待つので別）、`human:` は行える場所と補足（`human_guide`。#7055）ごとに分ける。手段の無い環境の行は
  その環境の Issue だけに入り、前の Issue を待つ行（`after:`）を持つ Issue は集めないので、待つ行がほかの行を止めない。行ごとに元の Issue と
  PR を添える。どの Issue にも `ndf: waiting` とラベル `ndf: release-checks` を付け、版上げの PR のマージを待つ `count:` の行を先頭に置く。
  マージの前に、元の Issue と分けた Issue の両方で同じ行を `ndf verify` が確かめないためである
- 版上げのマージ（リリース）の後（`move_on_release`）: 元の Issue を「確認は #<分けた Issue> へ移した」と書いて閉じる。前のバージョンの Issue は
  移さず閉じずに残す。閉じた Issue は飛ばすので、何度実行しても 1 回と同じ
- 分けた Issue はほかの条件待ちの Issue と同じく `ndf supervisor` が読む。`check:` の行は `ndf verify` が確かめ、通らなかった行は
  不具合として起票して行の文（元の Issue と PR を含む）から指す。揃ったものから `ndf run` へ流さずに閉じる（`MARK`。`queue.start_waits.verified`）
- 改善の測り直しの行（`run.remeasure`）は、起票するときに日付を外し、リリースの後にその日から数えた日付を書く（#6713）

版上げを持たないリポジトリ（版上げの PR を作らない設定）では何もしない。そこでのまとめ方は決めていない。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.core import tracker
from ndf.domains.run import human_guide, remeasure, start_conditions
from ndf.domains.run.issues import referenced_numbers
from ndf.domains.run.start_conditions import CHECK, HEADING, HUMAN
from ndf.domains.run.trackers import Tracker

_NAMESPACE = identity.FIXED_WORDS["workflow_namespace"]
# 確認の Issue のラベル（バージョンをまたいで前の Issue を探す）と、本文の目印（条件待ちの読み取りは本文だけを読むので、本文で見分ける）
LABEL = f"{_NAMESPACE}: release-checks"
MARK = f"<!-- {_NAMESPACE}: release-checks -->"
TITLE = "v{version} の確認"
# 題の文字数の上限（GitHub の 256 文字に収める）
_TITLE_CHARS = 200
# 本文に残す、そのバージョンの確認を分けた Issue の数。起票の途中で止まったかを次の実行が見分ける
_SPLIT = f"<!-- {_NAMESPACE}: release-checks-split {{count}} -->"
_SPLIT_READ = re.compile(_SPLIT.format(count="([0-9]+)"))
# 確認の Issue の、元の Issue の一覧の見出し
ORIGINS = "## 元の Issue"
# 集める行の種類（確認）。ほかの条件（`after:`・`count:`・`decide:`）が残る Issue は集めず、閉じない
CONFIRMS = (CHECK, HUMAN)
# 元の Issue の番号として読む形。Redmine のチケットは `#R<番号>` と書くが、前に書いた `#<番号>` の行も読む（#7151）
_ISSUE = rf"(?:{tracker.TICKET_MARK_FORMS}|#)([1-9][0-9]*)"
_ORIGIN = re.compile(rf"^\s*[-*]\s+{_ISSUE}")
# 確認の行の末尾に添える元の Issue と PR（`checks_body` が書き、`row_origins` が読む）
_ROW_ORIGIN = "（{issue}・PR #{pr}）"
_ROW_ORIGIN_READ = re.compile(rf"（{_ISSUE}・PR #([1-9][0-9]*)）$")
# チェックと一緒に足した文（`（…）`）が後ろに続いてもよい、行の文と元の Issue
_ROW_READ = re.compile(rf"^(.*)（{_ISSUE}・PR #[1-9][0-9]*）")


class Origin(NamedTuple):
    """確認を集める元の Issue 1 件: 番号・指した PR・移すチェックの無い行の文。"""

    issue: int
    pr: int
    rows: list[dict[str, Any]]


def title_of(version: str) -> str:
    return TITLE.format(version=version)


def confirm_rows(body: Optional[str]) -> list[dict[str, Any]]:
    """本文の `## 着手の条件` のチェックの無い行。確認（`check:`・`human:`）だけが残っていなければ空（集めず、閉じない）。"""
    left = [c for c in start_conditions.read_conditions(body) if not c["checked"]]
    return left if left and all(c["kind"] in CONFIRMS for c in left) else []


def origins_of(pulls: Mapping[int, Sequence[int]], issues: Mapping[int, Mapping[str, Any]]) -> list[Origin]:
    """含む PR → 指す Issue の番号 `pulls` と、Issue の番号 → 行（`Tracker.rows_of`）`issues` から、確認を集める元の Issue
    （番号の順）。開いていて条件待ちのラベルが付き、確認だけが残る Issue に限る。2 本の PR が同じ Issue を指せば、先の PR を添える。"""
    found: dict[int, Origin] = {}
    for pr in sorted(pulls):
        for number in pulls[pr]:
            if number in found or number not in issues or issues[number]["state"] != "open":  # 読めない番号の行は無い
                continue
            labels = {label["name"] for label in issues[number]["labels"]}
            rows = confirm_rows(issues[number]["body"])
            if start_conditions.LABEL in labels and rows:
                found[number] = Origin(number, pr, rows)
    return [found[n] for n in sorted(found)]


def _occasion(row: Mapping[str, Any]) -> str:
    """確認の行 `row` を済ませられる機会の名前。同じ名前の行を 1 つの Issue に入れる。"""
    if row["kind"] == CHECK:
        return f"AI（環境 {row['environment']}{' の測り直し' if remeasure.is_remeasure(row['text']) else ''}）"
    guide = human_guide.read_guide(row["text"])
    if guide is None:
        return "人（行える場所の記載なし）"
    return f"人（{guide.where}）"


def _by_occasion(origins: Iterable[Origin]) -> dict[str, list[Origin]]:
    """元の Issue の行を、済ませられる機会ごとに分けたもの（AI の行の機会が先で、名前の順）。"""
    groups: dict[str, list[Origin]] = {}
    for o in origins:
        for name in dict.fromkeys(map(_occasion, o.rows)):
            groups.setdefault(name, []).append(o._replace(rows=[r for r in o.rows if _occasion(r) == name]))
    return {name: groups[name] for name in sorted(groups)}


def checks_body(version: str, gate: str, origins: Sequence[Origin], count: int, ref: Callable[[int], str] = tracker.issue_ref) -> str:
    """分けた Issue 1 件の本文。`gate` は版上げの PR のマージを待つ検索（`count:` の行の検索）、`count` はそのバージョンで分けた Issue の数、
    `ref` は元の Issue の番号を管理先の書き方にする関数（`Tracker.ref`）。"""
    rows = [f"- {remeasure.undated(r['text'])}{_ROW_ORIGIN.format(issue=ref(o.issue), pr=o.pr)}" for o in origins for r in o.rows]
    listed = "".join(f"- {ref(o.issue)}（PR #{o.pr}）\n" for o in origins)
    return (
        f"{MARK}\n{_SPLIT.format(count=count)}\nv{version} に含まれる PR の残っている確認のうち、同じ機会に済ませられるものである。"
        "すべての行が済むと、ほかの確認の Issue を待たずに閉じる。元の Issue はリリース（版上げの PR のマージ）と同時に閉じる。"
        "`check:` の行は ndf verify が確かめ、通らなかった行は不具合として起票する。\n\n"
        f"{HEADING}\n\n- count: `{gate}` >= 1\n" + "\n".join(rows) + f"\n\n{ORIGINS}\n\n{listed}"
    )


def origin_numbers(body: Optional[str]) -> list[int]:
    """確認の Issue の本文の `## 元の Issue` の番号。"""
    section = start_conditions.section_text(body, ORIGINS)
    lines = [] if section is None else section.splitlines()
    return [int(m[1]) for m in map(_ORIGIN.match, lines) if m is not None]


def row_origins(texts: Iterable[str]) -> list[int]:
    """確認の行の文 `texts` の末尾が指す元の Issue の番号（重ねず、小さい順。#6720）。"""
    return sorted({int(m[1]) for m in map(_ROW_ORIGIN_READ.search, texts) if m is not None})


def row_pull(text: str) -> Optional[int]:
    """確認の行の文 `text` の末尾が指す PR の番号。元の Issue と PR を添えていない行は None。"""
    found = _ROW_ORIGIN_READ.search(text)
    return None if found is None else int(found[2])


def without_origin(text: str) -> str:
    """確認の行の文 `text` の、末尾に添えた元の Issue と PR を除いた文。"""
    return _ROW_ORIGIN_READ.sub("", text)


def split_origin(text: str) -> tuple[str, Optional[int]]:
    """確認の行の文 `text` を、元の Issue の添え書きより前の文と、元の Issue の番号に分ける。添え書きが無ければ番号は None。
    添え書きの後ろに、済んだことや日付の文が続いてもよい。"""
    found = _ROW_READ.match(text)
    return (text, None) if found is None else (found[1], int(found[2]))


def rows_left(body: Optional[str]) -> dict[str, int]:
    """確認の Issue の残りの確認の数: AI が確かめる行（`check`）・人の確認（`human`）。"""
    left = [c for c in start_conditions.read_conditions(body) if not c["checked"]]
    return {kind: sum(1 for c in left if c["kind"] == kind) for kind in CONFIRMS}


# --- Issue の管理先 ---


def _is_of(row: Mapping[str, Any], version: str) -> bool:
    """確認の Issue `row` が `version` のものか（#7065 の前に 1 つにまとめた Issue も含む）。"""
    title = title_of(version)
    return row["title"] == title or str(row["title"]).startswith(f"{title}: ")


def checks_of(issues: Tracker, version: str) -> list[dict[str, Any]]:
    """`version` の確認の Issue（一覧の行。番号の順）。"""
    return sorted((r for r in issues.labeled_rows(LABEL) if _is_of(r, version)), key=lambda r: int(r["number"]))


def _all_filed(rows: Sequence[Mapping[str, Any]]) -> bool:
    """開いている確認の Issue `rows` に、起票の時に分けた数が揃っているか。数を持たない Issue は、#7065 の前の 1 つにまとめたものである。"""
    counts = [1 if (found := _SPLIT_READ.search(r["body"])) is None else int(found[1]) for r in rows]
    return any(n <= len(rows) for n in counts)


def _filed_rows(rows: Iterable[Mapping[str, Any]]) -> set[tuple[int, str]]:
    """確認の Issue `rows` にもうある行（元の Issue の番号と、日付と PR を除いた文）。"""
    texts = (_ROW_READ.match(c["text"]) for r in rows for c in start_conditions.read_conditions(r["body"]))
    return {(int(m[2]), remeasure.undated(m[1])) for m in texts if m is not None}


def _close_unreleased(issues: Tracker, version: str, others: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """`version` の前の開いた確認の Issue `others` のうち、出さずにやめたバージョンのものを閉じ、残りを返す。待つ版上げの PR がマージされず、
    行が揃わないためである。残りの行の元の Issue がどれも開いていれば、リリースしていない。行は元の Issue から集め直す。"""
    origins = {int(r["number"]): row_origins(_left_texts(r["body"])) for r in others}
    states = issues.rows_of(sorted({n for found in origins.values() for n in found}))
    opened = {n for n, row in states.items() if row["state"] == "open"}
    dropped = {number for number, found in origins.items() if found and opened.issuperset(found)}
    for number in sorted(dropped):
        issues.close_with_note(number, f"元の Issue がどれも閉じていない（このバージョンは出していない）。確認は v{version} で起票し直す。")
    return [r for r in others if int(r["number"]) not in dropped]


def _left_texts(body: Optional[str]) -> list[str]:
    """本文のチェックの無い確認の行の文。"""
    return start_conditions.unchecked_texts(body, CONFIRMS)


def _unfiled_origins(issues: Tracker, pulls: Mapping[int, str], filed: Collection[tuple[int, str]]) -> list[Origin]:
    """含む PR（番号 → 本文）`pulls` が指す元の Issue の、まだ起票していない確認の行。`filed` は確認の Issue にもうある行（`_filed_rows`）。"""
    refs = {pr: referenced_numbers(body, issues.referenced) for pr, body in pulls.items()}
    found = origins_of(refs, issues.rows_of(sorted({n for numbers in refs.values() for n in numbers})))
    return [o._replace(rows=[r for r in o.rows if (o.issue, remeasure.undated(r["text"])) not in filed]) for o in found]


def gather_into(issues: Tracker, version: str, gate: str, pulls: Mapping[int, str]) -> list[int]:
    """含む PR（番号 → 本文）`pulls` に残った確認を機会ごとに分けて起票し、起票した番号を返す。前の実行が起票し終えていれば何もしない。
    途中で止まっていれば、開いた確認の Issue にまだ無い行だけを起票する。前のバージョンの Issue にある行も起票しない。"""
    opened = [r for r in issues.labeled_rows(LABEL) if r["state"] == "open"]
    own = [r for r in opened if _is_of(r, version) and issues.is_mine(r)]
    if _all_filed(own):
        return []
    filed = _filed_rows([*own, *_close_unreleased(issues, version, [r for r in opened if not _is_of(r, version)])])
    groups = _by_occasion(_unfiled_origins(issues, pulls, filed))
    count = len(own) + len(groups)
    labels = [start_conditions.LABEL, LABEL]
    made = []
    for name, group in groups.items():
        body = checks_body(version, gate, group, count, issues.ref)
        made.append(int(issues.create(f"{title_of(version)}: {name}"[:_TITLE_CHARS], body, labels)["number"]))
    return made


def _dated_body(body: str) -> str:
    """確認の Issue の本文 `body` の、日付の決まっていない改善の測り直しの行に、今日（リリースの日）から数えた日付を書いた本文（#6713）。"""
    today = datetime.now(timezone.utc).date()
    for c in start_conditions.read_conditions(body):
        body = body.replace(f"- {c['text']}", f"- {remeasure.dated(c['text'], today)}")
    return body


def _put_conditions(issues: Tracker, number: int, body: str) -> None:
    """Issue `number` の `## 着手の条件` を、書き換えた本文 `body` の同じ章に置き換える（ほかの文には触らない）。"""
    issues.put_in_body(number, HEADING, f"{HEADING}\n\n{start_conditions.conditions_text(body)}\n")


def move_on_release(issues: Tracker, version: str) -> None:
    """`version` をリリースした後、確認を移した元の Issue を閉じ、開いている確認の Issue の測り直しの行に日付を書く。
    前のバージョンの確認の Issue は、移さず閉じずに残す（#7065）。"""
    rows = checks_of(issues, version)
    _close_origins(issues, version, rows)
    for row in rows:
        if row["state"] == "open" and _dated_body(row["body"]) != row["body"]:
            _put_conditions(issues, int(row["number"]), _dated_body(issues.body(int(row["number"]))))


def _close_origins(issues: Tracker, version: str, rows: Sequence[Mapping[str, Any]]) -> None:
    """確認の Issue `rows` へ確認を移した元の Issue のうち、開いているものを閉じる。"""
    moved: dict[int, list[str]] = {}
    for row in rows:
        for origin in origin_numbers(row["body"]):
            moved.setdefault(origin, []).append(f"{issues.ref(int(row['number']))}（{row['title']}）")
    for origin, places in moved.items():
        if not issues.is_closed(origin):
            issues.close_with_note(origin, f"v{version} のリリースと同時に閉じる。残っていた確認は {'・'.join(places)} へ移した。")


def confirmations_note(issues: Tracker, version: str) -> str:
    """版上げの PR の承認の材料に載せる、`version` の確認の Issue の残りの数の合計。"""
    rows = checks_of(issues, version)
    if not rows:
        return f"v{version} に残る確認は無い"
    left = [rows_left(r["body"]) for r in rows]
    check, human = (sum(n[kind] for n in left) for kind in CONFIRMS)
    links = "・".join(issues.link(int(r["number"])) for r in rows)
    return f"{title_of(version)} {links}: 残り {check + human} 件（AI が確かめる {check} 件・人の確認 {human} 件）"
