"""`ndf supervisor` が起動する棚卸しの子プロセス（`ndf supervisor --stocktake`）: 棚卸しを無人で 1 回流す（#6439）。

1 つのリポジトリにつき同時に 1 本だけ流すよう、マシン間の棚卸しのロック（`lock.hold_stocktake`）を取ってから始める。取れなければ
何もせずに止まる（ほかのマシンの計画が流している）。そのときは結果に `lock.BUSY` を添え、`ndf supervisor` は止まりにせずロックが外れるのを
待つ。ロックには差分の起点（`diff_step`）を書き、断られた側が同じ差分を進めていたかを読む（#6648）。ロックは AI が動いている間、`run.pulse` の秒ごとに延ばす。

1. 差分の棚卸し（Skill `backlog-refinement` の `--depth diff`。`--since-ref` は呼び手が入力に書いた起点）を流す
2. 見直しと大整理を起動するか（`ndf issues due review|overhaul` と同じ判定）を見て、起動するものだけを流す。両方なら大整理を先にする

サブリポジトリ（`core/sub_repository`）では、流してよい範囲（`queue.scope`）の中の Issue だけを見る。`ndf issues` が候補・順位・反映を範囲で絞る（#7103）。

3. 深さが止まらずに終われば、担当者のいない実行できる Issue を本人に付ける（`take_ready`。#7118）。AI には付けさせない

4. 対応する Issue の無い開いている PR があれば、依存の更新の PR は規則で（`stocktake_updates`。#8175）、残りは AI に扱いを決めさせて反映する（`stocktake_pulls`。#7121）。進める PR はマージせず、
   結果に載せて計画へ渡す。前の棚卸しで人に聞くと決めてから変わっていない PR は、聞き直さずに前の行を引き継ぐ

5. トグル `operation.HANDS_OVER` がオンなら、3 の前に、AI が操作だけと回答した Issue に運用の Issue のラベルを付ける（`stocktake_operations`。#7176）

6. 差分の棚卸しの AI に、条件待ちに残る `human:` の行を渡し、前提が無くなったと回答した行に、3 の前に、根拠を添えて不要のマーカーを付ける
   （`stocktake_unneeded`。#7066）

7. 確かめ待ちの Issue（承認の済んでいない内容がある Issue）の本文は、棚卸しの AI に渡さない。シェルは `ndf issues` だけに絞り、指示に添える行から
   外し、AI の回答に反映・判断待ちとして載っても捨てる。計画に入れたいと選んだもの（`wanted`）は、守り（`issue_gate.FEATURE`）が On なら
   3 の前に進め方へ渡し、確かめに通らないうちは本人に付けない（`stocktake_wanted`。#7674）

8. 差分の棚卸しは、AI を呼ぶ前に候補と本文を集めて指示に載せる（`stocktake_material`。#8166）。差分も承認した番号も無ければ、順位待ちの番号に
   見積の段階だけを付けさせる短い呼び出しに替え、渡す Issue が無ければ AI を呼ばない。マイルストーンが無ければ順位の手順を指示から外し、
   AI が返した見積の段階をスクリプトが記録する。マイルストーンがあれば順位も先に算出し、前倒し・後ろ倒しの候補だけを渡す（#8175）

9. 前の棚卸しが見てから変わっていない Issue・判断待ち・操作だけかの判定・`human:` の行は、AI に渡さないか渡し直さない。見たものは、7 までと
   PR の扱いが済んだ後に記録する（`stocktake_seen`。#8167）

深さごとに AI（`Bash` で `ndf issues` を打つ）を 1 回呼び、直した件数・閉じた件数・人の判断待ち（承認の要る反映）を回答させる。
承認の要る反映は無人の経路の決まりどおり行わせず、`ndf supervisor` が人の判断待ちを `ndf ask` の質問にする。

入力（起点と、人が承認した番号）は `ndf supervisor` が状態の保存先の `IN` に書き、結果 JSON は標準出力の最後の 1 行に出す
（`ndf supervisor` が `OUT` へ向けて読む）。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli, contracts
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.contracts import limits, result
from ndf.core import places, settings, tracker
from ndf.core.converge.participants import READ_TOOLS
from ndf.domains.backlog import cli as backlog_cli
from ndf.domains.backlog import depth, reading, state, sub_scope
from ndf.domains.backlog.cli_input import ndf_settings
from ndf.domains.backlog.model import DIFF, OVERHAUL, REVIEW
from ndf.domains.queue import (
    events,
    open_pulls,
    release_run,
    stocktake_asks,
    stocktake_material,
    stocktake_operations,
    stocktake_pulls,
    stocktake_seen,
    stocktake_unneeded,
    stocktake_updates,
    stocktake_wanted,
    take_ready,
    verify_plan,
)
from ndf.domains.queue.owner_world import not_owned_reason
from ndf.domains.queue.shape import STOCKTAKE_LAST, STOCKTAKE_PENDING
from ndf.domains.run import issue_admission, issue_gate, lock, operation, pulse, skill_files, trackers
from ndf.domains.run.ai import Failed, Launch, call_ai, call_without_tools
from ndf.domains.run.spend import Spend

# 結果 JSON の tool と、計画がこの子プロセスを起動するオプション（`ndf supervisor --stocktake`）
TOOL = cli.tool_of(f"{__package__}.cli")
OPTION = "--stocktake"
PROMPT = "workflow/queue/stocktake.md"
SCHEMA = "workflow/queue/stocktake.schema.json"
# 操作だけの Issue を回答させる指示（トグルがオンのときだけ足す）
OPERATION_RULES = "workflow/queue/stocktake_operation.md"
# 候補を渡すとき・順位を付けるとき・マイルストーンが無いときだけ足す決まり
GATHERED_RULES = "workflow/queue/stocktake_gathered.md"
# 順位の算出を済ませてあるときの決まりと、前倒し・後ろ倒しの候補があるときだけ足す行（#8175）
RANKED_RULES, MOVES_RULES = "workflow/queue/stocktake_ranked.md", "workflow/queue/stocktake_moves.md"
RANKING_RULES, NO_RANKING_RULES = "workflow/queue/stocktake_ranking.md", "workflow/queue/stocktake_no_ranking.md"
# 見積だけの呼び出し（Tool を渡さない）
ESTIMATE_PROMPT, ESTIMATE_SCHEMA = "workflow/queue/stocktake-estimate.md", "workflow/queue/stocktake-estimate.schema.json"
ESTIMATE_SYSTEM = "あなたは、起票されたばかりの Issue に見積の段階を付ける担当です。決められた JSON だけを返します。"
# 間隔の設定のキーと、書いていないときの上限の設定
SETTING = "queue.stocktake_interval_seconds"
INTERVAL = "queue.stocktake-interval"
# 続いた版上げの差分の棚卸しを 1 回にまとめる間隔の上限の設定（#8175）
RELEASES_LIMIT = "queue.stocktake-releases"
# 順位待ちの番号だけを理由に棚卸しを待たせる件数と時間の設定のキーと、書いていないときの値を持つ上限の設定（#8165）
RANK_COUNT, RANK_SECONDS = "queue.stocktake_rank_count", "queue.stocktake_rank_seconds"
RANK_LIMIT = "queue.stocktake-ranks"
# 差分の棚卸しの AI の 1 回の秒の上限の方針（見直し・大整理は `ndf issues depth-limits` の秒）
LIMIT = "queue.stocktake-run"
# AI が読み込む Tool と、そのうち許す指定（#7674）。打てるコマンドは `ndf issues` だけで、書けるのは、その入力（plan など）と
# 長い出力を置く一時ディレクトリ `inputs` の中だけである。連結や置き換えで別のコマンドをつないでも断られる（2026-12-30 に claude 2.1.358 で確かめた）
TOOLS = "Bash,Read,Grep,Glob,Write"
ALLOWED = "Bash(ndf issues:*),Read,Grep,Glob,Edit(/{inputs}/**)"
# AI の環境へ重ねる値。Bash のコマンドごとに作業ディレクトリを始めのリポジトリへ戻す。無いと `inputs` への `cd` が後のコマンドにも残り、
# `ndf issues` が Git の外で止まる（#7876。2026-12-31 に claude 2.1.358 で確かめた）
ENV = {"CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR": "1"}
# `ndf supervisor` が書く入力・起動したプロセスの記録・標準出力・標準エラーのファイル（`ndf run` の記録の保存先の中）
IN, STARTED, OUT, ERR = "stocktake-run.in.json", "stocktake-run.json", "stocktake-run.out", "stocktake-run.err"
# レフェリーが反映すると決めた、次の棚卸しへ渡す Issue の番号（#6505）
APPROVED = "stocktake-approved.json"
# 結果の metrics のキー
KEY = events.STOCKTAKE
# 差分の起点のキー（入力・結果・計画の項目で同じ名前）
SINCE = "since"
# 入力の、AI を起動するアカウントの明示の名前のキー（無ければ None で、起動ごとに登録簿から選ぶ）
ACCOUNT = "ai_account"
# 結果の、本人に付けた Issue の番号と、付けられなかった理由（無ければ None）のキー（#7118。前のバージョンの結果には無い）
ASSIGNED, ASSIGN_NOTE = "assigned", "assign_note"
# 結果の、対応する Issue の無い PR ごとの扱い（`stocktake_pulls` の行）と、知らせる文（無ければ None）のキー（#7121。前のバージョンの結果には無い）
PULLS, PULLS_NOTE = "triaged", "triage_note"
# AI の回答の操作だけの Issue の番号と、結果の、運用の Issue のラベルを付けた番号・付けられなかった理由（無ければ None）のキー（#7176。トグルがオフなら無い）
OPERATIONS, LABELED, LABEL_NOTE = "operations", "labeled", "label_note"
# AI の回答の前提が無くなった `human:` の行と、結果の、不要のマーカーを付けた Issue の番号・付けなかった理由（無ければ None）のキー（#7066。前のバージョンの結果には無い）
UNNEEDED, MARKED, MARK_NOTE = "unneeded", "marked", "mark_note"
# AI の回答の、計画に入れたい確かめ待ちの番号と、結果の、確かめへ回した行・回せなかった理由（無ければ None）のキー（#7674。前のバージョンの結果には無い）
WANTED, CHECKED, CHECK_NOTE = "wanted", "checked", "check_note"
# AI の回答の見積の段階のキー（#8166）
ESTIMATES = "estimates"
# PR の行の、人に聞くと前の棚卸しが決めてから変わっていないので、引き継いだことの項目
CARRIED = "carried"
# PR の扱いを決める AI に許す Tool。材料は外の人の文を含みうるので、読むだけにする
PULL_TOOLS = READ_TOOLS
# 結果の、ほかが棚卸しのロックを持っていたときに、そのロックが同じ差分の起点の棚卸しを進めていたかのキー（#6648）
SAME = "same"
# 入力の、課題発見が起票して差分の棚卸しで順位を付けさせる Issue の番号のキー（#6576。前の形の入力には無い）
RANKS = "ranks"

# 深さ・起点・承認した番号 → AI の回答と使用量
Ask = Callable[[str, str, Sequence[int]], tuple[dict[str, Any], Spend]]
# 番号 → そのうち確かめ待ちの Issue
Waiting = Callable[[Collection[int]], set[int]]
# 付けない番号（人の判断待ち）と、確かめに通った番号 → 本人に付けた Issue
Assign = Callable[[Collection[int], Collection[int]], take_ready.Assigned]
# AI が計画に入れたいと選んだ確かめ待ちの番号 → 確かめへ回した結果
Admit = Callable[[Collection[int]], stocktake_wanted.Admitted]
# 操作だけの Issue の番号 → 運用の Issue のラベルを付けた結果
Label = Callable[[Collection[int]], stocktake_operations.Labeled]
# 前提が無くなったと AI が回答した `human:` の行 → 不要のマーカーを付けた結果
Mark = Callable[[Sequence[Mapping[str, Any]]], stocktake_unneeded.Marked]
# 確かめへ回せなかった番号と、計画へ渡す判断待ち → 見たものを記録する
Keep = Callable[[Collection[int], Sequence[Mapping[str, Any]]], None]
# 対応する Issue の無い PR の扱いを決めて反映した結果
Pulls = Callable[[], stocktake_pulls.Settled]


class After(NamedTuple):
    """深さが止まらずに済んだ後に行うことの口。`assign` は担当者のいない実行できる Issue を本人に付け、`pulls` は対応する Issue の無い PR の扱いを
    決めて反映し、`label` は AI が操作だけと回答した Issue に運用の Issue のラベルを付け（None なら付けない）、
    `mark` は AI が前提が無くなったと回答した `human:` の行に不要のマーカーを付け（None なら付けない）、
    `admit` は AI が選んだ確かめ待ちの Issue を確かめへ回し（None なら回さない）、
    `keep` は見たものを記録する（None なら記録しない。渡すのは、確かめへ回せなかった番号と、計画へ渡す判断待ち）。"""

    assign: Assign
    pulls: Pulls
    label: Optional[Label] = None
    mark: Optional[Mark] = None
    admit: Optional[Admit] = None
    keep: Optional[Keep] = None


def interval() -> float:
    """リリースを持たないリポジトリで差分の棚卸しを流す間隔の秒。設定に書いていなければ上限の設定の値。"""
    got = settings.Settings(None, None, os.environ).resolve(SETTING)
    return limits.seconds(INTERVAL) if got.scope == settings.DEFAULT else float(got.value)


def releases_interval() -> float:
    """続いた版上げの棚卸しを 1 回にまとめる間隔の秒。まとめ始めた版上げから数える。"""
    return limits.seconds(RELEASES_LIMIT)


def ranks_due(count: int, since: datetime, now: datetime) -> bool:
    """順位待ちの番号だけを理由に棚卸しを待たせるか: 番号が設定の件数に達したか、最も古い番号が入った時刻 `since` から設定の時間が過ぎた。"""
    got = settings.Settings(None, None, os.environ)
    most, seconds = got.resolve(RANK_COUNT), got.resolve(RANK_SECONDS)
    least = limits.value(RANK_LIMIT, "count") if most.scope == settings.DEFAULT else int(most.value)
    wait = limits.seconds(RANK_LIMIT) if seconds.scope == settings.DEFAULT else float(seconds.value)
    return count >= least or (now - since).total_seconds() >= wait


def _inputs_folder(main: Path) -> Path:
    """入力と出力を置く、`ndf run` の記録の保存先。"""
    return places.resolve("ndf-run", main)


def write_inputs(folder: Path, since_ref: str, approved: Sequence[int], account: Optional[str], ranks: Sequence[int] = ()) -> None:
    """起動する棚卸しの入力（差分の起点・人が承認した番号・AI を起動するアカウントの明示の名前・課題発見が起票して順位を付けさせる番号。#6576）を書く。"""
    folder.mkdir(parents=True, exist_ok=True)
    got = {SINCE: since_ref, "approved": list(approved), ACCOUNT: account, RANKS: list(ranks)}
    (folder / IN).write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")


def add_referee_approved(folder: Path, number: int) -> None:
    """レフェリーが反映すると決めた Issue `number` を、次の棚卸しへ渡す番号に足す。"""
    folder.mkdir(parents=True, exist_ok=True)
    kept = _referee_approved(folder)
    (folder / APPROVED).write_text(json.dumps(sorted({*kept, number})), encoding="utf-8")


def take_referee_approved(folder: Path) -> list[int]:
    """次の棚卸しへ渡す、レフェリーが反映すると決めた番号。返したら消す（次からは渡さない）。"""
    got = _referee_approved(folder)
    (folder / APPROVED).unlink(missing_ok=True)
    return got


def _referee_approved(folder: Path) -> list[int]:
    path = folder / APPROVED
    return [int(n) for n in json.loads(path.read_text(encoding="utf-8"))] if path.is_file() else []


def read_inputs(main: Path) -> dict[str, Any]:
    """`ndf supervisor` が書いた入力。"""
    return dict(json.loads((_inputs_folder(main) / IN).read_text(encoding="utf-8")))


def stocktake(
    main: Path,
    ask: Ask,
    due: Callable[[str], list[str]],
    hold: Callable[[Path], AbstractContextManager[Any]],
    after: After,
    waiting: Waiting = lambda _numbers: set(),
) -> dict[str, Any]:
    """棚卸しを 1 回流し、結果 JSON を返す。`ask` は深さ 1 つを AI に流させる口、`due` は深さを起動する条件（空なら起動しない）、
    `hold` はリポジトリの棚卸しのロック、`after` は深さが済んだ後に行うことの口、`waiting` は確かめ待ちの Issue を見分ける口。"""
    inputs = read_inputs(main)
    since, approved = str(inputs[SINCE]), [int(n) for n in inputs["approved"]]
    rows: list[dict[str, Any]] = []
    spent = Spend()
    charged: dict[str, Any] = {ASSIGNED: [], ASSIGN_NOTE: None, PULLS: [], PULLS_NOTE: None}
    try:
        with hold(main) as held, pulse.watch_step(lambda: _keep_lock(held)):
            held.keep(diff_step(since))  # 断られたほかのマシンが、同じ差分を進めているかをロックから読む（#6648）
            for name in _depths(rows, due):
                row, used = _run_depth(ask, name, since, approved, waiting)
                rows.append(row)
                spent += used
            if all(r["error"] is None for r in rows):
                charged, used = _finish(after, rows)
                spent += used
    except lock.Busy as exc:
        same = exc.holder is not None and exc.holder.step == diff_step(since)
        busy = {lock.BUSY: {"reason": str(exc), SAME: same}}
        return result.stopped(TOOL, "precondition", f"棚卸しを始めない: {exc}", metrics={KEY: {**_totals(since, rows, spent), **busy}})
    except lock.LockError as exc:
        return result.stopped(TOOL, "precondition", f"棚卸しを始めない: {exc}", metrics={KEY: _totals(since, rows, spent)})
    metrics = {KEY: {**_totals(since, rows, spent), **charged}}
    failed = next((r for r in rows if r["error"] is not None), None)
    if failed is not None:
        return result.stopped(TOOL, "precondition", f"{failed['depth']} の棚卸しが止まった: {failed['error']}", metrics=metrics)
    got = metrics[KEY]
    said = f"棚卸し（{'・'.join(r['depth'] for r in rows)}）: 直した {got['fixed']} 件・閉じた {got['closed']} 件・人の判断待ち {len(got['pending'])} 件{assigned_text(got, partial(tracker.shown_ref, main))}"
    return result.result(TOOL, result.OK, said, metrics=metrics)


def _across_depths(rows: Sequence[Mapping[str, Any]], key: str) -> list[Any]:
    """深さごとの行の `key` の並びを、1 つの並びにつなぐ。"""
    return [one for row in rows for one in row[key]]


def _finish(after: After, rows: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], Spend]:
    """深さが済んだ後に行うことを順に行い、結果に載せる値と使用量を返す。"""
    labeled: dict[str, Any] = {}
    if after.label is not None:
        marked = after.label(set(_across_depths(rows, OPERATIONS)))
        labeled = {LABELED: marked.numbers, LABEL_NOTE: marked.note}
    if after.mark is not None:
        unneeded = after.mark(_across_depths(rows, UNNEEDED))
        labeled |= {MARKED: unneeded.numbers, MARK_NOTE: unneeded.note}
    checked, unsettled = stocktake_wanted.Admitted([]), set[int]()
    if after.admit is not None:
        wanted = set(_across_depths(rows, WANTED))
        checked = after.admit(wanted)
        unsettled = wanted - {c["issue"] for c in checked.rows}
        labeled |= {CHECKED: checked.rows, CHECK_NOTE: checked.note}
    pending = _across_depths(rows, "pending")
    assigned = after.assign({p["issue"] for p in pending}, {c["issue"] for c in checked.rows if c["admitted"]})
    settled = after.pulls()
    if after.keep is not None:
        after.keep(unsettled, pending)
    charged = {ASSIGNED: assigned.numbers, ASSIGN_NOTE: assigned.note, PULLS: settled.rows, PULLS_NOTE: settled.note, **labeled}
    return charged, checked.spent + settled.spent


def assigned_text(got: Mapping[str, Any], shown: Callable[[int], str] = tracker.issue_ref) -> str:
    """本人に付けた Issue・運用の Issue のラベルを付けた Issue・人の行に不要のマーカーを付けた Issue の番号と付けられなかった理由、
    確かめへ回した Issue の結果、対応する Issue の無い PR の扱いの文。どれも無ければ空。
    `shown` は Issue の番号の書き方。"""
    said = _numbers_text("本人に付けた", got.get(ASSIGNED), shown) + _numbers_text("運用の Issue のラベルを付けた", got.get(LABELED), shown)
    said += _numbers_text("人の行に不要のマーカーを付けた", got.get(MARKED), shown)
    pulls = stocktake_pulls.rows_text(got[PULLS], shown) if PULLS in got else None
    checked = stocktake_wanted.checked_text(got[CHECKED], shown) if CHECKED in got else None
    more = [got.get(ASSIGN_NOTE), got.get(LABEL_NOTE), got.get(MARK_NOTE), checked, got.get(CHECK_NOTE), pulls, got.get(PULLS_NOTE)]
    return "。".join([said, *(m for m in more if m)])


def _numbers_text(what: str, numbers: Optional[Sequence[int]], shown: Callable[[int], str]) -> str:
    return f"・{what} {len(numbers)} 件（{' '.join(map(shown, numbers))}）" if numbers else ""


def diff_step(since: str) -> str:
    """棚卸しのロックに書く工程: 差分の起点 `since` の棚卸し（#6648）。"""
    return f"{DIFF} {since}"


def _keep_lock(held: lock.Held) -> None:
    """AI が動いている間、棚卸しのロックを延ばす。"""
    held.keep()


def _depths(rows: list[dict[str, Any]], due: Callable[[str], list[str]]) -> Iterator[str]:
    """流す深さの順: 差分の棚卸しの後に、見直しと大整理の起動の判定を打ち、起動するものを大整理・見直しの順に流す（両方を先に判定する）。
    前の深さが止まれば、その先は流さない。判定が設定の誤りなどで打てなければ、理由を行に残して止める。"""
    yield DIFF
    if rows[-1]["error"] is not None:
        return
    try:
        later = [name for name in (OVERHAUL, REVIEW) if due(name)]
    except (backlog_cli.Stop, depth.DepthError, state.StateError, GitError) as exc:
        rows.append({**_depth_row("due"), "error": f"見直し・大整理を起動するかを決められない: {exc}"})
        return
    for name in later:
        if rows[-1]["error"] is not None:
            return
        yield name


def _depth_row(name: str) -> dict[str, Any]:
    return {"depth": name, "fixed": 0, "closed": 0, "pending": [], "summary": None, "error": None}


def _drop_waiting(row: dict[str, Any], waiting: Waiting) -> None:
    """深さの行から、確かめ待ちの Issue を捨てる。`wanted` には、逆に確かめ待ちのものだけを残す（#7674）。"""
    operations = row[OPERATIONS] if OPERATIONS in row else []
    held = waiting({*row[WANTED], *operations, *(r["issue"] for r in [*row["pending"], *row[UNNEEDED]])})
    row[WANTED] = [n for n in row[WANTED] if n in held]
    row.update({k: [r for r in row[k] if r["issue"] not in held] for k in ("pending", UNNEEDED)})
    if operations:
        row[OPERATIONS] = [n for n in operations if n not in held]


def _run_depth(ask: Ask, name: str, since: str, approved: Sequence[int], waiting: Waiting) -> tuple[dict[str, Any], Spend]:
    """深さ `name` を 1 回流した行と使用量。AI が進められないと返した・失敗したら `error` に理由を残す。"""
    row = _depth_row(name)
    try:
        answer, spent = ask(name, since, approved)
    except Failed as exc:
        return {**row, "error": exc.reason}, exc.spent
    row.update({k: answer[k] for k in ("fixed", "closed", "pending", "summary")})
    row.update({k: answer[k] if k in answer else [] for k in (*((OPERATIONS,) if operation.HANDS_OVER else ()), UNNEEDED, WANTED)})
    _drop_waiting(row, waiting)
    blocked = answer["blocked"]
    if blocked is not None and blocked.strip():
        row["error"] = blocked.strip()
    return row, spent


def _totals(since: str, rows: Sequence[dict[str, Any]], spent: Spend) -> dict[str, Any]:
    """結果の metrics の棚卸しの値: 深さごとの行と、その合計。"""
    return {
        SINCE: since,
        "depths": list(rows),
        "fixed": sum(r["fixed"] for r in rows),
        "closed": sum(r["closed"] for r in rows),
        "pending": [{**p, "depth": r["depth"]} for r in rows for p in r["pending"]],
        **spent.fields(),
    }


def empty_result(since: Optional[str]) -> dict[str, Any]:
    """何も流せなかった棚卸しの結果の形。"""
    return {SINCE: since, "depths": [], "fixed": 0, "closed": 0, "pending": [], "error": None}


def ended(folder: Path) -> dict[str, Any]:
    """終わった棚卸しの結果（`empty_result` の形）。止まっていれば `error` に理由。結果を出さずに落ちたら標準エラーの最後の行を理由にする。
    ほかが棚卸しのロックを持っていて始めなかったものは、`lock.BUSY` に理由と同じ差分を進めていたか（`SAME`）を添える（#6648）。"""
    try:
        got = json.loads(release_run.written_last(folder / OUT))
        body, status, summary = got["metrics"][KEY], got["status"], got["summary"]
        out = {k: body[k] for k in (SINCE, "depths", "fixed", "closed", "pending")}
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた棚卸しは結果 JSON を出さない
        reason = f"棚卸しが結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}"
        return {**empty_result(None), "error": reason}
    busy = {lock.BUSY: body[lock.BUSY]} if lock.BUSY in body else {}
    used = {k: body[k] for k in Spend().fields() if k in body}  # 前のバージョンの子の結果には無い項目がある
    kept = (ASSIGNED, ASSIGN_NOTE, PULLS, PULLS_NOTE, LABELED, LABEL_NOTE, MARKED, MARK_NOTE, CHECKED, CHECK_NOTE)
    charged = {k: body[k] for k in kept if k in body}
    return {**out, **used, **charged, "error": None if status == result.OK else summary, **busy}


def scope_line(scope: Optional[str]) -> str:
    """棚卸しの AI に見せる、見てよい Issue の範囲（サブリポジトリでは流してよい範囲の中だけ。#7103）。"""
    held = "本人の担当と、担当者のいないものだけ（ほかの人の担当は `ndf issues` が除く）"
    if scope is None:
        return f"開いている Issue のうち、{held}"
    return f"`{scope}` の付いた Issue のうち、{held}。このリポジトリはサブリポジトリである"


class Left(NamedTuple):
    """条件待ちに残る行。`checks` は `check:` の行を確かめる予定（`verify_plan.check_waits`。#7188）、`humans` は差分の棚卸しで前提が残るかを
    見させる `human:` の行（`stocktake_unneeded.open_human_rows`。#7066）、`awaiting` は残りが確かめる行だけで、候補に入れない Issue
    （`verify_plan.awaiting_checks`。#8166）。"""

    checks: Sequence[Mapping[str, Any]] = ()
    humans: Sequence[Mapping[str, Any]] = ()
    awaiting: Collection[int] = ()


def ai_ask(
    main: Path,
    account: Optional[str],
    ranks: Sequence[int] = (),
    scope: Optional[str] = None,
    left: Optional[Left] = None,
    memories: Optional[list[stocktake_seen.Memory]] = None,
) -> Ask:
    """深さ 1 つを AI に流させる口。差分の棚卸しの秒は `queue.stocktake-run`、見直し・大整理は `ndf issues depth-limits` の秒。
    `ranks` は差分の棚卸しで順位を付けさせる、課題発見が起票した番号（#6576）、`scope` はサブリポジトリの棚卸しが見てよい範囲（#7103）、
    `left` は条件待ちに残る行（None なら無い）、`memories` は深さごとの見たものを足す先（None なら足さない。#8167）。"""
    rows = Left() if left is None else left

    def ask(name: str, since: str, approved: Sequence[int]) -> tuple[dict[str, Any], Spend]:
        try:
            desk = stocktake_material.open_material(main, trackers.open_tracker(main, lambda: hub_of(main)))
            material = stocktake_material.read_material(desk, stocktake_material.Request(name, since, approved, ranks, rows.awaiting))
        except Exception as exc:
            raise Failed(f"AI に渡す候補を集められない: {type(exc).__name__}: {exc}") from exc
        humans = desk.memory.new_humans(rows.humans, material.head) if name == DIFF and not material.is_same else []
        # 変わっていない Issue を外して候補が無くなっただけなら、残る `human:` の行は前と同じく AI に見させる
        if material.issues == [] and not (humans and material.unchanged):
            return _with_past(_not_called(material), desk, material), Spend()
        seconds = limits.seconds(LIMIT) if name == DIFF else depth.depth_seconds(ndf_settings(), name)
        if material.is_filed:
            answer, spent, _account = call_without_tools(
                ESTIMATE_SYSTEM, _estimate_prompt(desk, material), seconds, ESTIMATE_SCHEMA, account
            )
            kept = stocktake_material.record_estimates(desk, material, answer[ESTIMATES])
            said = f"差分が無いので、順位待ちの Issue に見積だけを付けた: {kept.note}"
            return {**_not_called(material), "fixed": kept.count, "summary": said}, spent
        with tempfile.TemporaryDirectory(prefix="ndf-stocktake-") as made:
            inputs = Path(made).resolve()
            shown = _Shown(name, since, approved, ranks, scope, rows._replace(humans=humans))
            prompt = _prompt(shown, material, inputs)
            # Skill は、プラグインの中の plan の形（`src`）とコントラクト（`contracts`）も指す
            readable = (main, skill_files.root().parent, inputs)
            launch = Launch(account, TOOLS, readable, ENV, allowed=ALLOWED.format(inputs=inputs))
            answer, spent, _account = call_ai(prompt, main, seconds, SCHEMA, launch)
        if material.digests:
            kept = stocktake_material.record_estimates(desk, material, answer[ESTIMATES] if ESTIMATES in answer else [])
            answer = {**answer, "summary": f"{answer['summary']}。{kept.note}"}
        answer = _with_past(answer, desk, material)
        if memories is not None:
            desk.memory.looks.append(_look_of(answer, material, humans))
            memories.append(desk.memory)
        return answer, spent

    return ask


def _with_past(answer: dict[str, Any], desk: stocktake_material.Desk, material: stocktake_material.Material) -> dict[str, Any]:
    """AI の回答に、前の棚卸しの判断を当てたもの: 渡し直さない判断待ちを除き、操作だけと見分けてある Issue を足す（#8167）。"""
    pending = desk.memory.new_pending(answer["pending"], material.current)
    notes = [answer["summary"]]
    if material.unchanged:
        notes.append(f"前の棚卸しから変わっていない Issue {len(material.unchanged)} 件は AI に渡さなかった")
    if left := len(answer["pending"]) - len(pending):
        notes.append(f"レフェリーへ渡してある判断待ち {left} 件は渡し直さなかった")
    known = desk.memory.judged(material.current) if operation.HANDS_OVER else {}
    found = {*(answer[OPERATIONS] if OPERATIONS in answer else []), *(n for n, is_operation in known.items() if is_operation)}
    return {**answer, "pending": pending, OPERATIONS: sorted(found), "summary": "。".join(notes)}


def _look_of(answer: Mapping[str, Any], material: stocktake_material.Material, humans: Sequence[Mapping[str, Any]]) -> stocktake_seen.Look:
    """AI の回答から、記録する見たもの。操作だけかは、本文を渡した Issue だけを、判定したことにする。"""
    handed = [] if material.issues is None else material.issues
    readable = [r["number"] for r in handed if r["result"] == reading.READABLE] if operation.HANDS_OVER else []
    judged = {**{n: n in answer[OPERATIONS] for n in readable}, **{n: material.judged[n] for n in readable if n in material.judged}}
    return stocktake_seen.Look(material.current, handed, judged, humans, material.head)


class _Shown(NamedTuple):
    """1 つの深さの指示に載せるもの（`ai_ask` の引数と、深さ・起点・人が承認した番号）。"""

    depth: str
    since: str
    approved: Sequence[int]
    ranks: Sequence[int]
    scope: Optional[str]
    left: Left


def _not_called(material: stocktake_material.Material) -> dict[str, Any]:
    """棚卸しの AI を呼ばなかった深さの回答。"""
    why = "差分も、見積を付ける順位待ちの Issue も無い" if material.is_filed else "候補の Issue が無い"
    return {"fixed": 0, "closed": 0, "pending": [], "summary": f"{why}ので、AI を呼ばなかった", "blocked": None}


def _numbers_or_none(numbers: Collection[int]) -> str:
    return ", ".join(map(str, numbers)) or "なし"


def _json_or_none(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False) if value else "なし"


def _estimate_prompt(desk: stocktake_material.Desk, material: stocktake_material.Material) -> str:
    """見積だけの呼び出しの指示: 順位待ちの Issue の本文と、見積の尺度。"""
    harm = "\n".join(f"- {name}: {low}〜{high}" for name, (low, high) in desk.config.harm_guide.items())
    return contracts.load_text(ESTIMATE_PROMPT).format(scale=list(desk.config.scale), harm=harm, issues=_json_or_none(material.issues))


def _prompt(shown: _Shown, material: stocktake_material.Material, inputs: Path) -> str:
    """深さ 1 つの棚卸しの指示。"""
    is_diff = shown.depth == DIFF
    rules = NO_RANKING_RULES if not material.has_milestones else RANKING_RULES if material.moves is None else RANKED_RULES
    ranking = contracts.load_text(rules).rstrip("\n").format(targets=_numbers_or_none(material.digests))
    if material.moves:
        ranking += "\n" + contracts.load_text(MOVES_RULES).rstrip("\n").format(moves=_json_or_none(material.moves))
    moves = (stocktake_asks.EARLIER, stocktake_asks.LATER) if material.has_milestones and material.moves != [] else ()
    marked = operation.prompt_rules(OPERATION_RULES)
    if marked and material.judged:
        marked += f"\n- 次の Issue は見分けが済んでいるので、操作だけかを見分けない: {_numbers_or_none(sorted(material.judged))}"
    return contracts.load_text(PROMPT).format(
        depth=shown.depth,
        skill=skill_files.root() / "backlog-refinement" / "SKILL.md",
        since_ref=shown.since,
        approved=_numbers_or_none(shown.approved),
        ranks=_numbers_or_none(shown.ranks if is_diff else ()),
        scope=scope_line(shown.scope),
        checks=_json_or_none(_scheduled(shown.left.checks, material)),
        humans=_json_or_none(shown.left.humans),
        candidates="手順 1 で集める" if material.issues is None else _json_or_none(material.issues),
        gathered="" if material.issues is None else contracts.load_text(GATHERED_RULES),
        ranking=ranking,
        approvals="・".join((stocktake_asks.WONT_DO, *moves)),
        operation=marked,
        inputs=inputs,
    )


def _scheduled(checks: Sequence[Mapping[str, Any]], material: stocktake_material.Material) -> dict[str, Any]:
    """`check:` の行の予定のうち、候補に入った Issue のもの。もう集め直さない行だけを文ごと渡し、ほかは Issue の番号だけにする。"""
    chosen = None if material.issues is None else {row["number"] for row in material.issues}
    rows = [r for r in checks if chosen is None or r["issue"] in chosen]
    waiting = sorted({r["issue"] for r in rows if not r["stopped"]})
    return {"waiting": waiting, "stopped": [r for r in rows if r["stopped"]]} if rows else {}


def due_of(main: Path) -> Callable[[str], list[str]]:
    """深さを起動する条件（`ndf issues due` と同じ判定。起動しなければ空）。"""
    saved = state.state_dir(main, Git(main).remote_repo())
    return lambda name: backlog_cli.due_now(saved, name)[0]


def waiting_of(main: Path) -> Waiting:
    """確かめ待ちの Issue を見分ける口。"""
    return lambda numbers: stocktake_wanted.waiting_among(trackers.open_tracker(main, lambda: hub_of(main)), numbers) if numbers else set()


def assign_of(main: Path, waiting: Optional[Waiting] = None, entry: Optional[Mapping[str, Any]] = None) -> Assign:
    """担当者のいない実行できる Issue を本人に付ける口。付けられなくても棚卸しの結果を失わず、理由を結果に残す。
    `waiting` があれば、確かめ待ちの Issue には、確かめに通ったものを除いて付けない（#7674）。
    `entry` は計画のリポジトリの項目で、前の棚卸しの判断待ちが決まっていない Issue にも付けない。"""

    def assign(skip: Collection[int], admitted: Collection[int]) -> take_ready.Assigned:
        def held(ready: Collection[int]) -> Collection[int]:
            return waiting({n for n in ready if n not in admitted}) if waiting is not None else ()

        try:
            return take_ready.take_ready(
                trackers.open_tracker(main, lambda: hub_of(main)), main, os.environ, {*skip, *awaiting_answer(main, entry)}, held
            )
        except Exception as exc:  # noqa: BLE001 ネットワーク: 管理先のどの失敗でも、済んだ棚卸しの結果を失わずに知らせる
            return take_ready.Assigned([], f"担当者のいない Issue を本人に付けられない: {type(exc).__name__}: {exc}")

    return assign


def awaiting_answer(main: Path, entry: Optional[Mapping[str, Any]]) -> set[int]:
    """前の棚卸しの判断待ちを、レフェリーかオーナーがまだ決めていない Issue。変わっていない Issue は AI に渡さず、回答の判断待ちにも載らないので、
    本人に付けないよう別に読む（#8167）。"""
    rows = entry[STOCKTAKE_PENDING] if entry is not None and STOCKTAKE_PENDING in entry else []
    return {r["issue"] for r in rows} | stocktake_asks.issues_asked(str(main))


def keep_of(main: Path, memories: Sequence[stocktake_seen.Memory]) -> Keep:
    """見たものを記録する口。書けなくても棚卸しの結果を失わず、次の棚卸しがもう一度見る。"""

    def keep(unsettled: Collection[int], handed_over: Sequence[Mapping[str, Any]]) -> None:
        try:
            for memory in memories:
                memory.save(unsettled, handed_over)
        except (OSError, state.StateError) as exc:
            print(f"{main} の棚卸しが見た Issue を記録できない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)

    return keep


def label_of(main: Path, scope: Optional[str]) -> Label:
    """操作だけの Issue に運用の Issue のラベルを付ける口。付けられなくても棚卸しの結果を失わず、理由を結果に残す。"""

    def label(numbers: Collection[int]) -> stocktake_operations.Labeled:
        try:
            return stocktake_operations.label_operations(trackers.open_tracker(main, lambda: hub_of(main)), numbers, scope)
        except Exception as exc:  # noqa: BLE001 ネットワーク: 管理先のどの失敗でも、済んだ棚卸しの結果を失わずに知らせる
            return stocktake_operations.Labeled([], f"運用の Issue のラベルを付けられない: {type(exc).__name__}: {exc}")

    return label


def unneeded_of(main: Path, scope: Optional[str]) -> Mark:
    """前提の無くなった `human:` の行に不要のマーカーを付ける口。付けられなくても棚卸しの結果を失わず、理由を結果に残す。"""

    def mark(found: Sequence[Mapping[str, Any]]) -> stocktake_unneeded.Marked:
        try:
            hub = hub_of(main)
            return stocktake_unneeded.mark_unneeded(trackers.open_tracker(main, lambda: hub), hub, found, scope)
        except Exception as exc:  # noqa: BLE001 ネットワーク: 管理先のどの失敗でも、済んだ棚卸しの結果を失わずに知らせる
            return stocktake_unneeded.Marked([], f"人の行に不要のマーカーを付けられない: {type(exc).__name__}: {exc}")

    return mark


def admit_of(main: Path, scope: Optional[str]) -> Admit:
    """棚卸しの AI が選んだ確かめ待ちの Issue を確かめへ回す口。回せなくても棚卸しの結果を失わず、理由を結果に残す。"""

    def admit(wanted: Collection[int]) -> stocktake_wanted.Admitted:
        def say(text: str) -> None:
            print(text, file=sys.stderr, flush=True)

        try:
            tracker = trackers.open_tracker(main, lambda: hub_of(main))
            desk = issue_admission.Desk(tracker, main, partial(issue_gate.tell_person, main, say), may_ask=partial(not_owned_reason, main))
            return stocktake_wanted.admit_wanted(desk, wanted, scope, _inputs_folder(main))
        except Exception as exc:  # noqa: BLE001 ネットワーク: 管理先のどの失敗でも、済んだ棚卸しの結果を失わずに知らせる
            return stocktake_wanted.Admitted([], note=f"確かめ待ちの Issue を確かめへ回せない: {type(exc).__name__}: {exc}")

    return admit


def pulls_of(main: Path, account: Optional[str], entry: Optional[Mapping[str, Any]]) -> Pulls:
    """対応する Issue の無い PR の扱いを、規則で決まらないものだけ AI に決めさせて反映する口。`entry` は計画のリポジトリの項目（計画に無ければ None）。
    できなくても棚卸しの結果を失わず、理由を結果に残す。"""
    last = None if entry is None else entry[STOCKTAKE_LAST]
    asked = {r["pr"]: r for r in (last[PULLS] if last and PULLS in last else []) if r["action"] == stocktake_pulls.ASK}

    def run() -> stocktake_pulls.Settled:
        spent = Spend()
        try:
            hub = hub_of(main)
            tracker = trackers.open_tracker(main, lambda: hub)
            desk = stocktake_pulls.Desk(hub, tracker, main, os.environ, () if entry is None else open_pulls.planned(entry))
            board = stocktake_pulls.read_board(desk)
            kept = [{**asked[n], CARRIED: True} for n, p in board.pulls.items() if n in asked and asked[n]["updated_at"] == p["updated_at"]]
            desk = desk._replace(skip={*desk.skip, *(r["pr"] for r in kept)})
            board = board._replace(pulls={n: p for n, p in board.pulls.items() if n not in desk.skip})
            if not board.pulls:
                return stocktake_pulls.Settled(kept, board.note)
            decided = _decide_pulls(main, account, hub, board)
            spent = decided.spent
            settled = stocktake_pulls.settle_rows(desk, decided.rows)
            notes = [n for n in (settled.note, decided.note) if n]
            return stocktake_pulls.Settled([*kept, *settled.rows], "。".join(notes) if notes else None, spent)
        except Exception as exc:  # noqa: BLE001 ネットワーク: GitHub と AI のどの失敗でも、済んだ棚卸しの結果を失わずに知らせる
            spent = exc.spent if isinstance(exc, Failed) else spent
            return stocktake_pulls.Settled([], f"対応する Issue の無い PR の扱いを決められない: {type(exc).__name__}: {exc}", spent)

    return run


def _decide_pulls(main: Path, account: Optional[str], hub: github.GitHub, board: stocktake_pulls.Board) -> stocktake_pulls.Settled:
    """`board` の PR の扱いを、規則で決まらないものだけ AI に決めさせた行（`stocktake_pulls.SCHEMA` の形。反映の前）。
    規則で決まったものがあれば、AI の失敗は知らせる文に残し、決まった扱いを失わない。"""
    ruled = stocktake_updates.decide_by_rule(hub, board)
    rest = {n: p for n, p in board.pulls.items() if n not in {d["pr"] for d in ruled}}
    if not rest:
        return stocktake_pulls.Settled(ruled)
    material = json.dumps(stocktake_pulls.material(board._replace(pulls=rest), hub.repo), ensure_ascii=False, indent=1)
    prompt = contracts.load_text(stocktake_pulls.PROMPT).format(material=material)
    launch = Launch(account, PULL_TOOLS, (main,))
    try:
        answer, spent, _account = call_ai(prompt, main, limits.seconds(LIMIT), stocktake_pulls.SCHEMA, launch)
    except Failed as exc:
        if not ruled:
            raise
        return stocktake_pulls.Settled(ruled, f"規則で決まらない PR の扱いを決められない: {exc.reason}", exc.spent)
    return stocktake_pulls.Settled([*ruled, *(d for d in stocktake_pulls.answered_rows(answer) if d["pr"] in rest)], spent=spent)


def hub_of(main: Path) -> github.GitHub:
    """コードのリポジトリの GitHub の読み書き。"""
    return backlog_cli.hub(Git(main).remote_repo())


def main(main_dir: Path, entry: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """`ndf supervisor --stocktake` の本体。`entry` は計画のリポジトリの項目（計画に無ければ None）。"""
    inputs = read_inputs(main_dir)
    ranks = [int(n) for n in inputs[RANKS]] if RANKS in inputs else []
    scope = sub_scope.stocktake_scope(main_dir, os.environ)
    checks = [] if entry is None else verify_plan.check_waits(entry)
    humans = [] if entry is None else stocktake_unneeded.open_human_rows(entry)
    waiting = waiting_of(main_dir)
    held = waiting({r["issue"] for r in [*checks, *humans]})  # 行の文は本文の写しなので、確かめ待ちの Issue の分は AI に渡さない（#7674）
    checks, humans = ([r for r in rows if r["issue"] not in held] for rows in (checks, humans))
    awaiting = set() if entry is None else verify_plan.awaiting_checks(entry)
    memories: list[stocktake_seen.Memory] = []
    ask = ai_ask(main_dir, inputs[ACCOUNT], ranks, scope, Left(checks, humans, awaiting), memories)
    pulls = pulls_of(main_dir, inputs[ACCOUNT], entry)
    label = label_of(main_dir, scope) if operation.HANDS_OVER else None
    is_guarded = issue_gate.is_on(main_dir)
    after = After(
        assign_of(main_dir, waiting if is_guarded else None, entry),
        pulls,
        label,
        unneeded_of(main_dir, scope),
        admit_of(main_dir, scope) if is_guarded else None,
        keep_of(main_dir, memories),
    )
    return stocktake(main_dir, ask, due_of(main_dir), lock.hold_stocktake, after, waiting)
