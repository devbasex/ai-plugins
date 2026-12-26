"""版上げに含まれる PR の残った確認を、バージョンごとの 1 つの Issue（「v<バージョン> の確認」）にまとめる（#6453）。

- 版上げの PR を作ったとき（`gather_into`）: 含む PR の本文が `Refs #<番号>` で指す、条件待ち（ラベル `ndf: waiting`）の開いた Issue の
  うち、残りの条件が確認（`check:`・`human:`）だけのものから、チェックの無い行を集め、まとめの Issue を起票する。行ごとに元の Issue と PR を
  添え、`check:` を環境の名前の順に、`human:` を後ろに並べる（同じ環境でできる確認を並べる）。`human:` の行の手順と行える場所
  （`human_guide`。#7055）は行の文の一部なので、まとめへも次のまとめへも一緒に移る。
  まとめの Issue には `ndf: waiting` とラベル `ndf: release-checks` を付け、版上げの PR のマージを待つ `count:` の行を先頭に置く。
  マージの前に、元の Issue とまとめの両方で同じ行を `ndf verify` が確かめないためである
- 版上げのマージ（リリース）の後（`move_on_release`）: 元の Issue を「確認は #<まとめ> へ移した」と書いて閉じる。前のバージョンのまとめに残った行を
  今のまとめへ移し、前のまとめを閉じる（古いバージョンの確認を積まない）。どちらも閉じた Issue は飛ばすので、何度実行しても 1 回と同じ
- まとめの Issue はほかの条件待ちの Issue と同じく `ndf supervisor` が読む。`check:` の行は `ndf verify` が確かめ、通らなかった行は
  不具合として起票して行の文（元の Issue と PR を含む）から指す。揃ったら `ndf run` へ流さずに閉じる（`MARK`。`queue.start_waits.verified`）
- 改善の測り直しの行（`run.remeasure`）は、まとめへ移すときに日付を外し、リリースの後にその日から数えた日付を書く（#6713）

版上げを持たないリポジトリ（版上げの PR を作らない設定）では何もしない。そこでのまとめ方は決めていない。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional

from ndf import identity
from ndf.core import tracker
from ndf.domains.run import remeasure, start_conditions
from ndf.domains.run.issues import referenced_numbers
from ndf.domains.run.start_conditions import CHECK, HEADING, HUMAN
from ndf.domains.run.trackers import Tracker

_NAMESPACE = identity.FIXED_WORDS["workflow_namespace"]
# まとめの Issue のラベル（バージョンをまたいで前のまとめを探す）と、本文の目印（条件待ちの読み取りは本文だけを読むので、本文で見分ける）
LABEL = f"{_NAMESPACE}: release-checks"
MARK = f"<!-- {_NAMESPACE}: release-checks -->"
TITLE = "v{version} の確認"
# まとめの Issue の、元の Issue の一覧の見出し
ORIGINS = "## 元の Issue"
# まとめに移す行の種類（確認）。ほかの条件（`after:`・`count:`・`decide:`）が残る Issue はまとめず、閉じない
CONFIRMS = (CHECK, HUMAN)
# 元の Issue の番号として読む形。Redmine のチケットは `#R<番号>` と書くが、前に書いた `#<番号>` の行も読む（#7151）
_ISSUE = rf"(?:{tracker.TICKET_MARK_FORMS}|#)([1-9][0-9]*)"
_ORIGIN = re.compile(rf"^\s*[-*]\s+{_ISSUE}")
# まとめの確認の行の末尾に添える元の Issue と PR（`summary_body` が書き、`row_origins` が読む）
_ROW_ORIGIN = "（{issue}・PR #{pr}）"
_ROW_ORIGIN_READ = re.compile(rf"（{_ISSUE}・PR #[1-9][0-9]*）$")


class Origin(NamedTuple):
    """まとめに入れる元の Issue 1 件: 番号・指した PR・移すチェックの無い行の文。"""

    issue: int
    pr: int
    rows: list[dict[str, Any]]


def title_of(version: str) -> str:
    return TITLE.format(version=version)


def confirm_rows(body: Optional[str]) -> list[dict[str, Any]]:
    """本文の `## 着手の条件` のチェックの無い行。確認（`check:`・`human:`）だけが残っていなければ空（まとめず、閉じない）。"""
    left = [c for c in start_conditions.read_conditions(body) if not c["checked"]]
    return left if left and all(c["kind"] in CONFIRMS for c in left) else []


def origins_of(pulls: Mapping[int, Sequence[int]], issues: Mapping[int, Mapping[str, Any]]) -> list[Origin]:
    """含む PR → 指す Issue の番号 `pulls` と、Issue の番号 → 行（`Tracker.rows_of`）`issues` から、まとめる元の Issue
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


def _by_environment(rows: Iterable[tuple[dict[str, Any], str]]) -> list[str]:
    """行（条件と箇条の文）を、`check:` は環境の名前の順（文が `check: <環境の名前>:` で始まる）、`human:` を後ろに並べた箇条。
    同じ文は 1 行にする。"""
    listed = sorted(rows, key=lambda r: (r[0]["kind"] != CHECK, r[0]["text"] if r[0]["kind"] == CHECK else ""))
    return list(dict.fromkeys(line for _row, line in listed))


def summary_body(version: str, gate: str, origins: Sequence[Origin], ref: Callable[[int], str] = tracker.issue_ref) -> str:
    """まとめの Issue の本文。`gate` は版上げの PR のマージを待つ検索（`count:` の行の検索）、`ref` は元の Issue の番号を
    管理先の書き方にする関数（`Tracker.ref`）。"""
    texts = ((row, remeasure.undated(row["text"]), o) for o in origins for row in o.rows)
    rows = _by_environment((row, f"- {text}{_ROW_ORIGIN.format(issue=ref(o.issue), pr=o.pr)}") for row, text, o in texts)
    listed = "".join(f"- {ref(o.issue)}（PR #{o.pr}）\n" for o in origins)
    return (
        f"{MARK}\nv{version} に含まれる PR の、残っている確認をまとめた。元の Issue はリリース（版上げの PR のマージ）と同時に閉じる。"
        "`check:` の行は ndf verify が確かめ、通らなかった行は不具合として起票する。\n\n"
        f"{HEADING}\n\n- count: `{gate}` >= 1\n" + "\n".join(rows) + f"\n\n{ORIGINS}\n\n{listed}"
    )


def origin_numbers(body: Optional[str]) -> list[int]:
    """まとめの Issue の本文の `## 元の Issue` の番号。"""
    section = start_conditions.section_text(body, ORIGINS)
    lines = [] if section is None else section.splitlines()
    return [int(m[1]) for m in map(_ORIGIN.match, lines) if m is not None]


def row_origins(texts: Iterable[str]) -> list[int]:
    """まとめの確認の行の文 `texts` の末尾が指す元の Issue の番号（重ねず、小さい順）。前のまとめから移した行の元の Issue も含む（#6720）。"""
    return sorted({int(m[1]) for m in map(_ROW_ORIGIN_READ.search, texts) if m is not None})


def without_origin(text: str) -> str:
    """まとめの確認の行の文 `text` の、末尾に添えた元の Issue と PR を除いた文。"""
    return _ROW_ORIGIN_READ.sub("", text)


def carried(body: str, moved: Sequence[str]) -> str:
    """まとめの Issue の本文 `body` の `## 着手の条件` の後ろに、前のまとめから移す行 `moved`（チェックの無い確認の行の文）を足した本文。
    同じ文の行は足さない。"""
    section = start_conditions.conditions_text(body)
    known = {c["text"] for c in start_conditions.read_conditions(body)}
    lines = [*([] if section is None else section.splitlines()), *(f"- {text}" for text in dict.fromkeys(moved) if text not in known)]
    return start_conditions.put_section(body, f"{HEADING}\n\n" + "\n".join(lines) + "\n")


def rows_left(body: Optional[str]) -> dict[str, int]:
    """まとめの Issue の残りの確認の数: AI が確かめる行（`check`）・人の確認（`human`）。"""
    left = [c for c in start_conditions.read_conditions(body) if not c["checked"]]
    return {kind: sum(1 for c in left if c["kind"] == kind) for kind in CONFIRMS}


# --- Issue の管理先 ---


def summary_of(issues: Tracker, version: str) -> Optional[dict[str, Any]]:
    """`version` のまとめの Issue（一覧の行）。無ければ None。"""
    return next((r for r in issues.labeled_rows(LABEL) if r["title"] == title_of(version)), None)


def gather_into(issues: Tracker, version: str, gate: str, pulls: Mapping[int, str]) -> Optional[int]:
    """含む PR（番号 → 本文）`pulls` から `version` のまとめの Issue を起票し、番号を返す。もうあれば起票せずにその番号、
    まとめる行が無ければ None。"""
    found = summary_of(issues, version)
    if found is not None:
        return int(found["number"])
    refs = {pr: referenced_numbers(body, issues.referenced) for pr, body in pulls.items()}
    wanted = sorted({n for found_ in refs.values() for n in found_})
    origins = origins_of(refs, issues.rows_of(wanted))
    if not origins:
        return None
    made = issues.create(title_of(version), summary_body(version, gate, origins, issues.ref), [start_conditions.LABEL, LABEL])
    return int(made["number"])


def _dated_body(body: str) -> str:
    """まとめの Issue の本文 `body` の、日付の決まっていない改善の測り直しの行に、今日（リリースの日）から数えた日付を書いた本文（#6713）。"""
    today = datetime.now(timezone.utc).date()
    for c in start_conditions.read_conditions(body):
        body = body.replace(f"- {c['text']}", f"- {remeasure.dated(c['text'], today)}")
    return body


def _put_conditions(issues: Tracker, number: int, body: str) -> None:
    """Issue `number` の `## 着手の条件` を、書き換えた本文 `body` の同じ章に置き換える（ほかの文には触らない）。"""
    issues.put_in_body(number, HEADING, f"{HEADING}\n\n{start_conditions.conditions_text(body)}\n")


def move_on_release(issues: Tracker, version: str) -> Optional[int]:
    """リリースした `version` のまとめの Issue へ確認を移す: 元の Issue を閉じ、前のバージョンのまとめの残りを移して前のまとめを閉じる。
    まとめの Issue の番号を返す（無ければ何もせず None）。"""
    rows = issues.labeled_rows(LABEL)
    found = next((r for r in rows if r["title"] == title_of(version)), None)
    if found is None:
        return None
    number = int(found["number"])
    _close_origins(issues, version, number, found["body"])
    if found["state"] != "open":  # 確認が済んで閉じたまとめへは移さない（移した行が読まれずに残る）
        return number
    if _dated_body(found["body"]) != found["body"]:
        _put_conditions(issues, number, _dated_body(issues.body(number)))
    for old in (r for r in rows if r["state"] == "open" and int(r["number"]) != number):
        _take_over(issues, version, number, old)
    return number


def _close_origins(issues: Tracker, version: str, number: int, body: str) -> None:
    """まとめの Issue `number`（本文 `body`）へ確認を移した元の Issue のうち、開いているものを閉じる。"""
    for origin in origin_numbers(body):
        if not issues.is_closed(origin):
            note = f"v{version} のリリースと同時に閉じる。残っていた確認は {issues.ref(number)}（{title_of(version)}）へ移した。"
            issues.close_with_note(origin, note)


def _take_over(issues: Tracker, version: str, number: int, old: dict[str, Any]) -> None:
    """前のまとめ `old` の済んでいない確認の行をまとめの Issue `number` へ移し、前のまとめを閉じる。"""
    moved = [c["text"] for c in start_conditions.read_conditions(old["body"]) if not c["checked"] and c["kind"] in CONFIRMS]
    if moved:
        _put_conditions(issues, number, _dated_body(carried(issues.body(number), moved)))
    issues.close_with_note(int(old["number"]), f"残っていた確認は {issues.ref(number)}（{title_of(version)}）へ移した。")


def confirmations_note(issues: Tracker, version: str) -> str:
    """版上げの PR の承認の材料に載せる、まとめの Issue の残りの数。"""
    found = summary_of(issues, version)
    if found is None:
        return f"v{version} にまとめる確認は無い"
    left = rows_left(found["body"])
    total = sum(left.values())
    return f"{title_of(version)} {issues.link(int(found['number']))}: 残り {total} 件（AI が確かめる {left[CHECK]} 件・人の確認 {left[HUMAN]} 件）"
