"""棚卸しの AI が前提が無くなったと回答した `human:` の行に、根拠を添えて不要のマーカーを付ける（#7066）。

見つけるのは AI、付けるのはスクリプトである。不要のマーカーは、行頭のチェックと、行の末尾の理由と根拠である:

    - [x] human: 一覧の件数を見る（不要: 一覧の画面が無くなった。根拠 #12）

行頭のチェックで表すので、条件待ち・`--status` の人の行・確認の Issue を閉じる処理は、済んだ行と同じに読む。根拠は前提を無くした PR か
Issue で、マージ済みの PR か閉じた Issue と確かめられなければ付けない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.github import GitHub
from ndf.core.tracker import is_ticket_ref
from ndf.domains.backlog import actions
from ndf.domains.queue import start_waits
from ndf.domains.queue.shape import WAITS
from ndf.domains.queue.stocktake_operations import visible_rows
from ndf.domains.run import start_conditions
from ndf.domains.run.trackers import Tracker

_NOTE = "不要: {reason}。根拠 {evidence}"
# 根拠の番号の Issue か PR の状態を読む GraphQL と、済んだ状態
_STATE = (
    "query($o: String!, $n: String!, $i: Int!) { repository(owner: $o, name: $n) { issueOrPullRequest(number: $i) {"
    " ... on Issue { issueState: state } ... on PullRequest { pullState: state } } } }"
)
_DONE = ({"issueState": "CLOSED"}, {"pullState": "MERGED"})
# 理由に使えない文字。確認の行の末尾の（#<Issue>・PR #<PR>）と見分けられなくなる
_BRACKETS = str.maketrans("（）", "  ")


class Marked(NamedTuple):
    """不要のマーカーを付けた行のある Issue の番号と、知らせる文（付けなかった理由。無ければ None）。"""

    numbers: list[int]
    note: Optional[str] = None


def open_human_rows(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """計画のリポジトリ `entry` の条件待ちに残る `human:` の行（Issue の番号と、本文のままの文）。"""
    rows = [{"issue": w["issue"], "text": c["text"]} for w in entry[WAITS] for c in start_waits.human_work_of(w)]
    return [r for r in rows if r["text"] != start_waits.NO_CONDITIONS]


def mark_unneeded(tracker: Tracker, hub: GitHub, found: Sequence[Mapping[str, Any]], scope: Optional[str]) -> Marked:
    """AI の回答 `found`（`issue`・`text`・`reason`・`evidence`）の行のうち、棚卸しが見てよい Issue の、根拠を確かめられたものにマーカーを付ける。
    `hub` は根拠の PR と Issue を読む、コードのリポジトリの GitHub。"""
    if not found:
        return Marked([])
    seen = {r["number"] for r in visible_rows(tracker, {f["issue"] for f in found}, scope)}

    def mark(row: dict[str, Any]) -> Optional[str]:
        number, evidence = row["number"], row["evidence"].strip()
        if number not in seen:
            return "棚卸しが見てよい開いた Issue でない"
        if not _evidence_done(tracker, hub, evidence):
            return f"根拠「{evidence}」が、マージ済みの PR か閉じた Issue でない"
        reason = " ".join(row["reason"].translate(_BRACKETS).split()).rstrip("。")
        note = _NOTE.format(reason=reason, evidence=evidence)
        section = start_conditions.tick_human(tracker.body(number), [row["text"].strip()], note)
        if section is None:
            return f"チェックの無い「{row['text']}」の行が無い"
        tracker.put_in_body(number, start_conditions.HEADING, section)
        return None

    done, failed = actions.each_number([{**f, "number": f["issue"]} for f in found], mark)
    why = "・".join(f"{tracker.ref(f['number'])}（{f['error']}）" for f in failed)
    return Marked(list(dict.fromkeys(done)), f"不要のマーカーを付けなかった人の行: {why}" if failed else None)


def _evidence_done(tracker: Tracker, hub: GitHub, evidence: str) -> bool:
    """根拠 `evidence`（`#番号`・`owner/repo#番号`・チケットの `#R番号`）が、マージ済みの PR か閉じた Issue・チケットか。読めない形なら偽。"""
    ref = start_conditions.condition_of(f"- {start_conditions.AFTER}: {evidence}")
    if ref is None or ref["kind"] != start_conditions.AFTER:
        return False
    if is_ticket_ref(evidence):
        return tracker.is_closed(ref["number"])
    owner, name = (ref["repo"] or hub.repo).split("/", 1)
    (repository,) = hub.graphql(_STATE, {"o": owner, "n": name, "i": ref["number"]}).values()
    return repository is not None and repository["issueOrPullRequest"] in _DONE
