"""`ndf supervisor` の条件待ち: 本文に `## 着手の条件`（`run.start_conditions`）を持ち、ラベル `ndf: waiting` の付いた Issue を、
条件が揃うまで流さない（#6154）。止まり・同じ失敗にも数えない。

条件の SSOT は本文で、計画（DBOS）には読み取った条件・前回の評価の結果と時刻・本文の更新時刻を残す。読む量を抑えるため:

- 本文はラベルで絞った開いている Issue の一覧（REST 1 回）で読み、更新時刻（`updated_at`）が前の周と同じ Issue は読み直さない
- `after` の名指しした Issue の状態と `count` の検索の件数は、1 回の GraphQL にまとめて読む。`count` は条件ごとに `queue.count` の秒に 1 回まで
- `human` は本文だけで決まる。行頭のチェックか、条件を初めて読んだ後に人が書いた `## 進行` で揃う。NDF が書いた行（`issue_body.PROGRESS_HEADS`）では
  揃わない（#7102）。`human` の行が 2 つ以上あれば、どの行の結果かを見分けられないので、行頭のチェックだけで揃う（#7065）
- `decide` も本文だけで決まる。行頭のチェックで揃う。人へは `ndf ask` の質問で聞き、回答でチェックを付ける（`queue.decisions`。#6437）
- `check` も本文だけで決まる。AI が環境で確かめて付けた行頭のチェックで揃う（`queue.verify_results`。#6386）

ラベルが外れてキューにある間に本文へ条件が足されることがあるので、キューから始める直前にも本文を読み、揃っていなければ始めずに
ラベルを付けて条件待ちへ戻す（`queued_waits`・`observe.hold_unready`。#7093）。`## 進行` で済んだ `human` の行には、揃ったときにチェックを付ける。

揃ったらラベルを外し、判断を待たずにキューの先頭へ入れる（blocked by が閉じたときと同じ。#6068）。判断の AI は使わない。
ただし `check:` の行を持つ Issue と、バージョンの確認の Issue（`run.release_checks`。#6453）は、確認が残っていただけなので、流さずに閉じる（`verified`。#6386）。
`check:` の行があっても、確かめでない受け入れ条件が残り、マージ済みの PR が無い Issue は、まだ作っていないので閉じずに流す（`UNBUILT`。#7453）。
設計の承認が済み、実装も確かめも残らない Issue も、流さずに閉じる（`design_only`。#7400）。
ただしマージ済みの設計に「変更要求」の回答がある Issue は、ほかの条件が残っていても流して設計を直す（`redesigning`。#7192）。
ただし人の要望で人の作業を待たせた Issue（`people`）は、揃っても流さずに判断し直す（#6330）。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from ndf.core import issue_body
from ndf.core.issue_body import blocking_start
from ndf.domains.queue import acceptance_rows
from ndf.domains.queue.shape import PEOPLE, UNJUDGED, VERIFYING, WAITS, held_here, issue_name, repeated_issues, waiting_issues
from ndf.domains.run import criteria_marks, design_first, design_move, design_only, human_guide, leftover, lock, release_checks
from ndf.domains.run.issues import Ref
from ndf.domains.run.start_conditions import (
    AFTER,
    CHECK,
    COUNT,
    DECIDE,
    HEADING,
    HUMAN,
    LABEL,
    reached,
    read_conditions,
)

# 条件待ちの行の、本文から読んだ条件の行の項目
AWAITING = "awaiting"
# `count` の検索を読み直す最短の秒の設定
COUNT_EVERY = "queue.count"
# 条件待ちの行の項目の名前: 「変更要求」の回答がある設計の PR と、その PR がマージ済みで設計を直すために流すか（#7192）
REDESIGN, REDESIGNING = "redesign", "redesigning"
# 条件待ちの行の項目の名前: 要求の承認を待つか、承認の後にまだ作っていないか（`criteria_marks.builds_next`。#7077）
BUILDS = "builds"
# 条件待ちの行の項目の名前: 設計書か画面モックを先に作るかの判定（まだなら None）と、初期開発か（`UNNEEDED` の添字）ごとの必要でなくなった作る前の承認（`design_move.unneeded`。#7278）
FIRST, UNNEEDED = "design_first", "unneeded"
# 条件待ちの行の項目の名前: 設計の承認が済み、実装するものが残っていないか（`design_only.is_settled`。#7400）
DESIGNED = "designed"
# 条件待ちの行の項目の名前: `check:` の行があり、確かめでない受け入れ条件が残るか（本文で決まる）と、そのうちマージ済みの PR も無く、まだ作っていないか（#7453）
UNMADE, UNBUILT = "unmade", "unbuilt"
# 条件待ちの行の項目の名前: 検証リクエストの「期待と違う」で起票した不具合（`acceptance_rows.bugs_in`。#7246）
BUGS = "bugs"
# 本文に条件が 1 つも無い、ラベルだけの Issue に置く人の作業
NO_CONDITIONS = f"本文に `{HEADING}` を書くか、ラベル `{LABEL}` を外す"
# マージ後の確かめが済んだ Issue を閉じる理由（#6386）
VERIFIED = "マージ後の確かめが済んだ"
# 設計を書けば終わる Issue を閉じる理由（#7400）
DESIGN_DONE = "設計の承認が済み、残りが無い"
# `## 進行` に結果が書かれて済んだ `human:` の行に、チェックと一緒に足す文（#7093）
TICKED = "本文の `## 進行` で済んだ"
# 人の作業が済んだことの書き方（`--status` と知らせに添える）
HUMAN_DONE = "済んだら、その行の先頭を `- [x]` にするか、本文の `## 進行` に結果を書く"
# 人の行が 2 つ以上ある Issue の書き方。`## 進行` の結果は、どの行のものかを見分けられない（#7065）
HUMAN_DONE_EACH = "済んだ行ごとに、その行の先頭を `- [x]` にする"


def refreshed_waits(rows: Sequence[Mapping[str, Any]], cached: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """ラベルの付いた開いている Issue の一覧 `rows`（番号・`updated_at`・本文）と計画の前の値 `cached` から、条件待ちの行。

    本文の更新時刻が前と同じ Issue は前の値をそのまま使い、変わった Issue だけ条件を読み直す。前と同じ条件の評価の結果と時刻は引き継ぐ。"""
    before = {w["issue"]: w for w in cached}
    out: list[dict[str, Any]] = []
    for row in rows:
        old = before.get(row["number"])
        same = old is not None and old["updated_at"] == row["updated_at"] and UNMADE in old  # 前のバージョンが読んだ行は読み直す（#7192）
        out.append(dict(old) if old is not None and same else _wait_row(row, old))
    return out


def queued_waits(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """これから始めるキューの Issue `rows`（番号・`updated_at`・本文）のうち、着手を待たせる行が残るものの、条件待ちの行（#7093）。
    `after`・`count` は、まだ読んでいないので揃っていないとする。"""
    return refreshed_waits([r for r in rows if blocking_start(r["body"])], [])


def blocks_start(row: Mapping[str, Any]) -> bool:
    """着手を待たせる条件が、まだ揃っていないか。`check` はマージ後の確かめで、揃うと流さずに閉じるので待たせない。"""
    return any(c["kind"] != CHECK for c in unmet_of(row))


def unticked_human(row: Mapping[str, Any]) -> list[str]:
    """`## 進行` に結果が書かれて済んだ、行頭のチェックの無い `human:` の行の文。"""
    return [c["text"] for c in row[AWAITING] if c["kind"] == HUMAN and c["met"] and not c["checked"]]


def waits_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """Issue の一覧の 1 件の番号・本文の更新時刻・本文と、流しているマシンのラベルがあるか。"""
    return {**{k: row[k] for k in ("number", "updated_at", "body")}, "running": running_of(row)}


def running_of(row: Mapping[str, Any]) -> bool:
    """Issue の一覧の 1 件にラベル `ndf: running (<マシン>)` があるか。ラベルを持たない管理先（Redmine）の行は無いと読む（#6804）。"""
    return "labels" in row and any(str(label["name"]).startswith(lock.LABEL) for label in row["labels"])


def written_rows(rows: Sequence[Mapping[str, Any]], busy: Collection[int]) -> list[Mapping[str, Any]]:
    """ラベルの付いた Issue の一覧 `rows` から、`ndf run` が流している（計画が流している `busy` か、ラベル `ndf: running` のある `running`）のに
    本文に `## 着手の条件` がまだ無い Issue を除く。`ndf run` はラベルを付けてから章を書くので、その間に読んでも人の作業待ちとしない（#6804）。"""
    return [r for r in rows if not (r["number"] in busy or r.get("running")) or read_conditions(r["body"])]


def _human_reported(found: Sequence[Mapping[str, Any]], progress: Optional[str], first: Optional[str]) -> bool:
    """条件を初めて読んだときの `## 進行`（`first`）の後に、人が結果を書いたか。人の作業の行が 2 つ以上なら、結果がどの行のものか分からないので偽（#7065）。"""
    said = issue_body.human_progress(progress)
    return sum(c["kind"] == HUMAN for c in found) == 1 and bool(said) and said != issue_body.human_progress(first)


def _put_met(condition: dict[str, Any], reported: bool, prev: Optional[Mapping[str, Any]]) -> None:
    """条件が済んだかを書く。NDF が測る条件は、済みのチェックが無ければ、前に読んだ同じ条件 `prev` の評価を引き継ぐ。"""
    kind, checked = condition["kind"], condition["checked"]
    if kind == HUMAN:
        condition["met"] = checked or reported
        return
    # 対になる Issue の組で待たないことにした `after:` は、チェックを付けて済んだとする（#7229）
    condition["met"] = kind in (DECIDE, CHECK, AFTER) and checked
    if kind not in (DECIDE, CHECK) and not condition["met"] and prev is not None:
        condition.update({k: prev[k] for k in ("met", "found", "checked_at") if k in prev})


def _wait_row(row: Mapping[str, Any], old: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """本文から条件待ちの行を作る。`progress` は条件を初めて読んだときの `## 進行`（人の作業が済んだかを比べる元）。"""
    progress = leftover.progress_of(row["body"])
    first = progress if old is None else old["progress"]
    kept = {} if old is None else {(c["kind"], c["text"]): c for c in old[AWAITING]}
    found = read_conditions(row["body"]) or [{"kind": HUMAN, "text": NO_CONDITIONS, "checked": False}]
    reported = _human_reported(found, progress, first)
    for c in found:
        _put_met(c, reported, kept.get((c["kind"], c["text"])))
    verdict = design_first.first_in(row["body"])
    body = "" if row["body"] is None else row["body"]
    confirms, designed = release_checks.MARK in body, design_only.is_settled(row["body"])
    return {
        "issue": row["number"],
        "updated_at": row["updated_at"],
        "progress": first,
        AWAITING: found,
        "confirms": confirms,
        REDESIGN: criteria_marks.redesign_of(row["body"]),
        BUILDS: row["body"] is not None and criteria_marks.builds_next(row["body"]),
        FIRST: verdict,
        DESIGNED: designed,
        UNMADE: not (confirms or designed) and any(c["kind"] == CHECK for c in found) and _criteria_remain(body),
        UNNEEDED: [list(design_move.unneeded(body, verdict, initial)) for initial in (False, True)],
        BUGS: acceptance_rows.bugs_in(row["body"]),
    }


def _criteria_remain(body: str) -> bool:
    """本文 `body` に、マージの後に確かめるだけの行（`check:`・`human:`）でない、チェックの無い受け入れ条件が残るか。"""
    return any(not leftover.only_checks([text]) for text in criteria_marks.unchecked_criteria(body))


def unmade_issues(waits: Iterable[Mapping[str, Any]]) -> tuple[list[int], list[int]]:
    """マージ済みの PR があるかを読む Issue と、そのうち条件が揃い、閉じるか流すかをすぐ決める Issue（#7453）。"""
    rows = [
        w for w in waits if w[UNMADE] and w[REDESIGN] is None and not w[BUILDS]
    ]  # 設計を直すか、承認の後に作る Issue は、読まなくても閉じない
    return [w["issue"] for w in rows], [w["issue"] for w in rows if not unmet_of(w)]


def mark_unbuilt(waits: Iterable[dict[str, Any]], unbuilt: Collection[int]) -> None:
    """まだ作っていない Issue `unbuilt` を、条件待ちの行へ写す（#7453）。"""
    for w in waits:
        w[UNBUILT] = w["issue"] in unbuilt


def _open_of_kind(waits: Iterable[Mapping[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [c for w in waits for c in w[AWAITING] if c["kind"] == kind and not c["met"]]


def bugs_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """人の行の不具合。前の形の計画に残った行には項目が無い。"""
    return list(row[BUGS]) if BUGS in row else []


def due_reads(waits: Sequence[Mapping[str, Any]], now: datetime, every: float) -> tuple[list[Ref], list[str]]:
    """これから読む、名指しした Issue・人の行の不具合と、検索。`count` は前に読んでから `every` 秒を過ぎたものだけ。"""
    named = [*_open_of_kind(waits, AFTER), *(b for w in waits for b in bugs_of(w))]  # 不具合は開き直されるので、閉じた後も読む
    refs = list(dict.fromkeys((c["repo"], c["number"]) for c in named))
    late = [
        c
        for c in _open_of_kind(waits, COUNT)
        if c.get("checked_at") is None or (now - datetime.fromisoformat(c["checked_at"])).total_seconds() >= every
    ]
    return refs, list(dict.fromkeys(c["query"] for c in late))


def mark_reads(waits: Sequence[Mapping[str, Any]], closed: Mapping[Ref, bool], counts: Mapping[str, int], at: str) -> None:
    """読んだ結果を条件へ写す。`at` は読んだ時刻。"""
    for c in _open_of_kind(waits, AFTER):
        if (ref := (c["repo"], c["number"])) in closed:
            c.update(met=closed[ref], checked_at=at)
    for bug in (b for w in waits for b in bugs_of(w)):
        if (ref := (bug["repo"], bug["number"])) in closed:
            bug["closed"] = closed[ref]
    for c in _open_of_kind(waits, COUNT):
        if c["query"] in counts:
            c.update(met=reached(c, counts[c["query"]]), found=counts[c["query"]], checked_at=at)


def unmet_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """まだ揃っていない条件。設計を直すために流す Issue は、直した後に待つので空。これから作る Issue の `check:` は、マージの後に確かめるので
    待たない（設計の PR のマージで残った行。#7077）。"""
    if row.get(REDESIGNING):
        return []
    return [c for c in row[AWAITING] if not c["met"] and not (row.get(BUILDS) and c["kind"] == CHECK)]


def verified(row: Mapping[str, Any]) -> bool:
    """条件に `check:` の行を持つか、バージョンの確認の Issue（`confirms`。#6453）か、設計の承認が済んで実装の残らない Issue（#7400）か。どれも確認だけが残っていたので、揃っても `ndf run` へ
    流し直さずに閉じる（#6386）。「変更要求」の回答がある設計は直し（#7192）、要求の承認の後は作るので（#7077）、閉じない。まだ作っていない Issue も、
    作る前に `check:` を待っていただけなので閉じない（#7453）。`confirms` の無い行は、この項目を足す前の計画に残った行である。"""
    if row.get(REDESIGN) is not None or row.get(BUILDS) or row.get(UNBUILT):
        return False
    return bool(row.get("confirms") or row.get(DESIGNED)) or any(c["kind"] == CHECK for c in row[AWAITING])


def closing_reason(row: Mapping[str, Any]) -> tuple[str, str]:
    """条件の揃った確認の Issue（`verified`）を閉じる理由と、本文に残す根拠。"""
    if row.get(DESIGNED) and all(c["kind"] == DECIDE for c in row[AWAITING]):
        return DESIGN_DONE, f"設計が承認され、実装も確かめも残っていない（本文の `{design_only.HEADING}`）"
    return VERIFIED, "着手の条件がすべて済んだ（`check:` の行は ndf verify が確かめた）"


def human_work_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """まだ済んでいない人の作業。"""
    return [c for c in unmet_of(row) if c["kind"] == HUMAN]


def decisions_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """まだ決まっていない、決めること（`decide`。レフェリーが決め、決まらなければオーガナイザーへ上げる。#6488）。"""
    return [c for c in unmet_of(row) if c["kind"] == DECIDE]


def wait_text(row: Mapping[str, Any]) -> str:
    """まだ揃っていない条件を 1 つの文にする。検索は前に読んだ件数を添える。"""
    return " / ".join(f"{c['text']}（今 {c['found']} 件）" if "found" in c else c["text"] for c in unmet_of(row))


def human_work_text(row: Mapping[str, Any]) -> str:
    """人がすることと、済んだことの書き方。"""
    alone = sum(c["kind"] == HUMAN for c in row[AWAITING]) == 1
    return f"{' / '.join(c['text'] for c in human_work_of(row))}。{HUMAN_DONE if alone else HUMAN_DONE_EACH}"


def before_build(row: Mapping[str, Any]) -> bool:
    """これから作るか設計を直す Issue か。作った後の残りを書くと、設計と要求の承認の行は着手の条件から無くなる（#7246）。
    設計の承認が済んで実装の残らない Issue は、行が残っていてもこれから作らない（#7400）。"""
    if row.get(DESIGNED):
        return False
    return row.get(REDESIGN) is not None or bool(row.get(BUILDS)) or any("design" in c for c in row[AWAITING])


def human_keys_of(row: Mapping[str, Any]) -> dict[str, str]:
    """人の作業の文 → 手順を直しても変わらないキー（済んだ行も含む。#7246）。"""
    return acceptance_rows.row_keys(row[AWAITING])


def human_rows_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """まだ済んでいない人の作業を 1 件ずつ分けた形: 文・手順・テスト手順書の場所・行える場所・OS・元の Issue（#7064）。"""
    return [_human_row(c["text"], row["issue"]) for c in human_work_of(row)]


def _human_row(text: str, issue: int) -> dict[str, Any]:
    """`human:` の行の文 `text` を分けた形。手順か行える場所の欠けた行は、書きかけの手順を文に残し、手順・行える場所・OS・手順書の場所をどれも None にする。
    元の Issue は、バージョンの確認の Issue の行なら末尾が指す Issue、ほかは行のある Issue `issue`。"""
    guide = human_guide.read_guide(text)
    what = release_checks.without_origin(text) if guide is None else human_guide.without_guide(text)
    steps = dict.fromkeys(human_guide.Guide._fields) if guide is None else guide._asdict()
    if steps["procedure"] is not None:
        path, _, heading = steps["procedure"].partition("#")
        steps["procedure"] = {"path": path, "heading": heading}
    origin = next(iter(release_checks.row_origins([text])), issue)
    return {"text": what.removeprefix(f"{HUMAN}:").strip(), **steps, "issue": origin}


def keep_baseline(waits: Sequence[dict[str, Any]], number: int, before: Optional[str], after: Optional[str]) -> None:
    """本文の `## 進行` を `before` から `after` へ書き換えた Issue `number` の、人の作業が済んだかを比べる元を `after` へ進める。
    ndf supervisor が書いた決めることの回答（#6437）で、同じ Issue の `human:` の行まで済んだと読まないためである。
    比べる元が `before` と違う（人が先に結果を書いた）なら変えない。"""
    for w in waits:
        if w["issue"] == number and w["progress"] == before:
            w["progress"] = after


def people_row(number: int, work: str, progress: Optional[str]) -> dict[str, Any]:
    """人の要望で人の作業 `work` を待たせた Issue の、条件待ちの行。`progress` は待たせる前の `## 進行` で、次に本文を読んだときに
    比べる元になる（計画が条件を読む前に人が結果を書いても揃う。#6330）。更新時刻を持たないので、次の周が本文を読み直す。"""
    return {
        "issue": number,
        "updated_at": None,
        "progress": progress,
        AWAITING: [{"kind": HUMAN, "text": work, "checked": False, "met": False}],
    }


def rejudge_people(entry: dict[str, Any], freed: Sequence[int]) -> list[int]:
    """条件が揃った Issue `freed` のうち、人の要望で人の作業を待たせた Issue（`people`）を流さずに条件待ちから外し、判断へ渡す出来事にする。
    残りの番号を返す。人の結果を読んで閉じるか流すかを決めるのは判断で、流し直しても AI が変えるものが無いことがあるためである（#6330）。"""
    people = set(entry[PEOPLE])
    back = [n for n in freed if n in people]
    entry[WAITS] = [w for w in entry[WAITS] if w["issue"] not in back]
    entry[PEOPLE] = [n for n in entry[PEOPLE] if n not in back]
    entry[UNJUDGED] = [*entry[UNJUDGED], *(f"{issue_name(entry, n)} の人の作業の結果が本文に書かれた" for n in back)]
    return [n for n in freed if n not in people]


def keep_people(entry: dict[str, Any]) -> None:
    """人の作業を待たせた Issue のうち、条件待ちから外れたもの（人がラベルを外した・閉じた）を `people` から外す。"""
    waiting = waiting_issues(entry)
    entry[PEOPLE] = [n for n in entry[PEOPLE] if n in waiting]


def free_waits(entry: dict[str, Any], freed: Sequence[int]) -> None:
    """条件が揃った Issue `freed` を条件待ちと確かめ待ちから外してキューの先頭へ入れ、待っている Issue をキューから外す。
    流している・止まった・人に問うている・同じ失敗でやめた Issue は入れない。"""
    gone = set(freed)
    entry[WAITS] = [w for w in entry[WAITS] if w["issue"] not in gone]
    entry[VERIFYING] = [v for v in entry[VERIFYING] if v["issue"] not in gone]
    waiting = waiting_issues(entry)
    entry["queue"] = [n for n in entry["queue"] if n not in waiting]
    held = {*held_here(entry), *repeated_issues(entry)}
    entry["queue"] = [*(n for n in freed if n not in held), *entry["queue"]]
