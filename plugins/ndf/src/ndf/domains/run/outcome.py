"""`ndf run` の終わり方: 進めた Issue の行と要約を組み、止まった・起動し直す・リリースした結果 JSON を出す。

Issue を進める手順は `advance` が持ち、ここは進め終えた `Job` だけを読む。リリースは止まった Issue が無いときだけ行う。
"""

from __future__ import annotations

import importlib
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli
from ndf.contracts import result
from ndf.core import places, tracker
from ndf.domains.hooks import out_of_scope
from ndf.domains.ask import window
from ndf.domains.run import after_merge, answered, condition_route, detach, flow, lock, on_github, release_held, report, spend, transient

TOOL = cli.tool_of(f"{__package__}.cli")
# 同時に進める数・AI に許す Tool・集計の最終工程を読む定義（どのモードの定義も同じ値を持つ）
WORKFLOW = "prototype"
# 端末の文の Issue の表の列（使用量はトークンの量で出し、API の単価で換算したドルは出さない。#6351）
COLUMNS = (
    ("Issue", "name"),
    ("結果", "result"),
    ("PR", "pr"),
    *report.USED_COLUMNS,
    ("文書", "docs"),
    ("工程", "step"),
    ("理由", "reason"),
    ("作業場所", "worktree"),
)


def job_item(job: flow.Job) -> dict[str, Any]:
    """進めた Issue 1 件の、結果の items の行。使用量は機械が読む換算の額 `usd` と、トークンの量 `tokens`・従量の接続で払った額
    `usd_metered`・人が読む 1 行 `used`（サブスクリプションのアカウントだけならドルを書かない。#6351）。"""
    data = job.data
    state = flow.issue_result(data)
    row = {"kind": "issue", "name": f"#{job.number}", "result": state, "pr": data.get("pr")}
    row |= {**{k: data[k] for k in flow.SPENT}, spend.USED: spend.used_line(data)}
    row["docs"], row["mode"] = data.get("docs"), data.get("mode")
    if data.get("ci_reruns"):
        row["ci_reruns"] = data["ci_reruns"]
    if data.get("base_moves"):  # 続けるときに変えた宛て先（#7022）
        row["base_moves"] = data["base_moves"]
    if found := out_of_scope.found_in(data):  # AI が見つけた範囲外の Issue（#7568）
        row[out_of_scope.KEY] = list(found)
    if unwritten := data.get(after_merge.UNWRITTEN):  # マージの後の書き込みのうち、書けなかったもの（#7801）
        row[after_merge.UNWRITTEN] = unwritten
    if said := data.get(answered.LAST_ANSWER):  # 人の最後の承認・却下と、回答した人（#8248）
        row[answered.LAST_ANSWER] = said
    if job.restarted is not None:
        row["restarted"] = job.restarted
    if state == flow.PARTIAL:
        return {**row, "unmet": data["unmet"], **condition_route.route_item(data)}
    if state in (flow.DONE, flow.CLOSED):
        return row
    stopped = {**row, "step": data["step"], "reason": data["reason"], "worktree": data.get("worktree"), **condition_route.route_item(data)}
    if state == flow.WAITING:
        return {**stopped, "approval": data["approval"], **_gate_ask(job.number, data["approval"], f"ndf run {job.number}", job.ticket())}
    return {**stopped, "disk": data["disk"]} if "disk" in data else stopped


def _gate_ask(
    target: window.Target, approval: Mapping[str, Any], rerun: str, ticket: Optional[tracker.TicketLink] = None
) -> dict[str, Any]:
    """承認ゲート（Issue の番号か版上げの `release`）を人との窓口の口で問う形（`ask`）。`rerun` は回答の後に打つ `ndf run`、
    `ticket` は Redmine のチケットの名前と URL。
    GitHub の上の承認かマージと、遊んで確かめる回答を待つものは、ここでは人へ問わないので空。"""
    if on_github.awaited_elsewhere(approval) is not None:
        return {}
    asked = window.of(os.environ).ask(window.Gate(target, approval, rerun, ticket=ticket))
    return {"ask": {"window": asked.window, **asked.metrics}}


def _finished_summary(merged: int, partial: int, closed: int) -> str:
    """止まった Issue が無いときの要約の文。"""
    summary = f"{merged} 件の Issue をマージした"
    if partial:
        summary += f"（うち {partial} 件は満たしていない受け入れ条件が残り、Issue を開いたまま残した。残りは items の unmet）"
    if closed:
        summary += f"（ほかに {closed} 件は Issue が閉じているので流していない）"
    return summary


def recorded_rows(folder: Path, numbers: Sequence[int] = ()) -> list[dict[str, Any]]:
    """`ndf run` の記録の保存先 `folder` の、Issue ごとの集計の行（`report.rows`。着手からマージまでの終わりは工程の定義 `WORKFLOW` の `lead_until`）。"""
    return report.rows(folder, flow.load(WORKFLOW)["lead_until"], numbers)


class ReleaseAsk(NamedTuple):
    """`--release` の求め: 幅・`--approve` か・`--commit` の出すコミット（省けば None。#7020）・`--hotfix` の PR の番号（#7451）・承認した人の名前。"""

    level: str
    approve: bool
    commit: Optional[str]
    hotfix: tuple[int, ...] = ()
    by: Optional[str] = None


def _release(ask: ReleaseAsk, main: Path, jobs: Sequence[flow.Job]) -> tuple[dict[str, Any], str]:
    """バージョンを上げて出し、結果と、出したコミットに含まれない Issue の知らせ（無ければ空）を返す。
    出した Issue は記録に残し、もう一度実行しても 2 度出さない。含まれない Issue は出したと記録しない（#7020）。
    止まった版上げの残りだけを行ったときは、新しい版上げを始めていないことも知らせる（`release_sync`。#6822）。"""
    rows = recorded_rows(places.prepare("ndf-run", main))
    release = importlib.import_module("ndf.domains.run.release")
    given = {"hotfix": ask.hotfix} if ask.hotfix else {}
    if ask.approve and not jobs:
        release_held.keep_answerer(main, ask.by)
    out = release.release(ask.level, main, rows, ask.approve and not jobs, ask.commit, **given)
    pulls = {j.number: j.data["pr"] for j in jobs if j.data.get("pr") is not None} if "commit" in out else {}
    resumed = f"止まっていた v{out['version']} の版上げの残りを終えた。{out['next']}" if "next" in out else ""
    missed, why = list(pulls), "マージが含まれない"
    if pulls:
        try:
            missed = release.left_out(main, out["commit"], pulls)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 出した後なので失敗にせず、確かめられない Issue を出したと記録しない
            why = f"マージが含まれるかを確かめられない（{exc}）"
    for job in jobs:
        if job.number not in missed:
            job.save(released=True)
            flow.keep(job)
    if not missed:
        return out, resumed
    names, shown = [f"#{n}" for n in missed], "・".join(j.name for j in jobs if j.number in missed)
    note = f"リリースした v{out['version']} のコミット {out['commit'][:12]} に {shown} の{why}ので、リリース済みと記録していない"
    return {**out, "left_out": names}, "。".join(filter(None, (note, resumed)))


def _relaunch_stop(jobs: Sequence[flow.Job], fields: Mapping[str, Any], mark: Optional[str]) -> Optional[int]:
    """NDF の新しいバージョンのために止まった Issue があれば、終了コードの表の `relaunch` で終える。無ければ None。

    `fields` は結果に添える items・metrics・warnings。`--detached` のマーカー `mark` があれば、繰り返しが次に打つ新しいバージョンの `bin/ndf` をその隣へ書く（#5856）。"""
    moved = next((m for j in jobs if (m := detach.relaunching(j.data)) is not None), None)
    if moved is None:
        return None
    detail = (
        f"NDF の新しいバージョン {moved['to']} がある（動いているのは {moved['from']}）。"
        f"{moved['entrypoint']} で同じ引数で実行すると、新しいバージョンで続きから進む"
    )
    fields = {**fields, "metrics": {**fields["metrics"], "relaunch": moved}}
    return result.emit(detach.relaunch_result(TOOL, detail, moved["entrypoint"], mark, **fields), columns=COLUMNS)


def _release_stop(exc: Exception, level: str, summary: str, fields: Mapping[str, Any]) -> int:
    """幅 `level` のリリースが終わらなかった結果を出す。版上げの PR の承認を待つもの（`release.ApprovalWaiting`）なら承認の材料と続け方、
    ほかは失敗の理由。`fields` は結果に添える items・metrics・warnings、`summary` はマージした Issue の要約。
    やり直す回数を使い切った一時的な失敗は、停止理由を `transient` にする（`ndf supervisor` が流し直す。#6622）。
    ほかのマシンか同じマシンの別のプロセスが版上げのロックを持っていれば、metrics の `release` に `lock.BUSY` を立てる（`ndf supervisor` が待つ。#6648）。"""
    if isinstance(exc, lock.Busy):
        fields["metrics"]["release"] = {lock.BUSY: str(exc)}
    if not hasattr(exc, "approval"):
        detail = f"{summary}が、リリースに失敗した: {exc}" if fields["items"] else f"リリースに失敗した: {exc}"
        kind = "transient" if transient.is_transient(exc) else "unknown"
        return result.emit(result.stopped(TOOL, kind, detail, **fields), columns=COLUMNS)
    fields["metrics"]["release"] = {"approval": exc.approval, **_gate_ask(window.RELEASE, exc.approval, f"ndf run --release {level}")}
    how = f"済んだ後に --release {level}" if on_github.KEY in exc.approval else f"利用者が承認した後にだけ --release {level} --approve"
    detail = f"{exc}。{how}（Issue の番号は省く）を添えてもう一度実行すると続きから進む"
    name = exc.approval["pr"] or exc.approval["version"]  # 版上げの PR を作らない形は PR が空（#7133）
    gaps = [{"kind": "release", "name": name, "reason": str(exc)}]
    return result.emit(result.stopped(TOOL, "incomplete", detail, gaps=gaps, **fields), columns=COLUMNS)


def _counts_of(items: Sequence[Mapping[str, Any]], stopped: int) -> dict[str, Any]:
    """進めた Issue の行 `items` の件数と使用量（`job_item` と同じ項目の和）。`stopped` は止まった Issue の件数。"""
    closed = sum(1 for i in items if i["result"] == flow.CLOSED)
    return {"done": len(items) - stopped - closed, "stopped": stopped, flow.CLOSED: closed, **spend.total(items)}


def _already_released(jobs: Sequence[flow.Job]) -> bool:
    """進めた Issue のすべてを、前の実行でもうリリースしたか。"""
    return bool(jobs) and all(j.data.get("released") for j in jobs)


def conclude(jobs: Sequence[flow.Job], notes: Sequence[str], main: Path, ask: Optional[ReleaseAsk], mark: Optional[str]) -> int:
    """進め終えた `jobs` の結果 JSON を出して終了コードを返す。止まった Issue が無ければ、先に `ask` のリリースを行う。

    `ask` は `--release` を省けば None、`mark` は `--detached` のマーカー、`notes` は結果の `warnings`。"""
    items = [job_item(j) for j in jobs]
    left = [i for i in items if i["result"] not in (flow.DONE, flow.PARTIAL, flow.CLOSED)]
    metrics = _counts_of(items, len(left))
    fields: dict[str, Any] = {"items": items, "metrics": metrics, "warnings": notes}
    relaunched = _relaunch_stop(jobs, fields, mark)
    if relaunched is not None:
        return relaunched
    if left:
        gaps = [{"kind": i["step"], "name": i["name"], "reason": i["reason"]} for i in left]
        detail = f"{len(items)} 件のうち {len(left)} 件が止まった。理由を直して（承認待ちなら、{flow.ANSWER_HINT}）同じコマンドをもう一度実行すると続きから進む"
        return result.emit(result.stopped(TOOL, "incomplete", detail, gaps=gaps, **fields), columns=COLUMNS)
    partial = metrics["partial"] = sum(1 for i in items if i["result"] == flow.PARTIAL)
    summary = _finished_summary(metrics["done"], partial, metrics[flow.CLOSED]) if items else "リリースした"
    if ask is not None and not _already_released(jobs):
        try:
            metrics["release"], note = _release(ask, main, jobs)
        except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、マージした Issue の結果を添えて止まる
            return _release_stop(exc, ask.level, summary, fields)
        if ask.approve and not jobs:
            said = answered.with_answerer("版上げを承認した", ask.by)
            metrics["release"], summary = {**metrics["release"], answered.LAST_ANSWER: said}, f"{summary}。{said}"
        if note:
            summary, fields["warnings"] = f"{summary}。{note}", [*notes, note]
    return result.emit(result.result(TOOL, result.OK, summary, **fields), columns=COLUMNS)
