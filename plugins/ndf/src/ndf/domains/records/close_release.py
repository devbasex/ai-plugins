"""`ndf records close-release`: 対応の記録があるリリースの Issue を閉じ、閉じた後に確かめ直し、確認の表を整理する（#4735 の決定 2・決定 4）。

順は設計（分割）の `close-release` の順 1〜7 のとおり（以下、閉じた後の確かめ直し）。打ち直しも同じ順で、前の回に保存した `records` の出力は使わない。

1. 対応の記録の最新を読む（`record_read.read_with_map`。含めた PR の本文も読む指定）。無ければ何も書かずに `not_applicable` で、
   `outputs` に `release-steps records --bodies` と同じ形の読み出し結果を載せる（担当は保存して `close-check --records` へ進む）
2. 対象の Issue のうち開いていて状態ファイルに無いものを `close_decide.close_verdict` にかけ、閉じてよいものを閉じる
3. 閉じた直後に、応答の `closed_at` と確認対象のハッシュ値を状態ファイル（メインディレクトリの `.ndf/closing/`）に書き足す
4. すべて閉じた後に、対応の記録を読み直す
5. 状態ファイルの Issue を読み直した記録で同じ判定にかけ、`close_decide.after_close` が `reopen` なら開き直す
6. 対象の Issue と状態ファイルの Issue のうち、今閉じているものの確認の表を整理する（`acceptance_prune.prune_one`。コピーは順 4 の記録）
7. 状態ファイルを消す

読み直し・開き直し・表の整理に失敗すれば状態ファイルを残して `incomplete` で、打ち直すと続きから進む。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple, Optional

from filelock import FileLock, Timeout

from ndf import cli, contracts
from ndf.adapters.git import Git
from ndf.adapters.github import GitHub, GitHubError, unreadable
from ndf.adapters.publish import Publisher
from ndf.contracts import facts, result
from ndf.core import issue_body
from ndf.domains.records import close_decide as cd
from ndf.domains.records import requirements_cmd
from ndf.domains.release import acceptance_prune, record_read
from ndf.domains.release.acceptance_record_decide import AcceptanceError, AcceptanceMap
from ndf.progress import flow

TOOL = cli.tool_of(f"{__package__}.cli")
# 状態ファイルの保存先（保存先の表 `locations`）と、ファイルの表（`ndf-files`）の行
LOCATION, STATE_FILE = "ndf-closing", "close-release-state"
# Issue の状態と本文の照会で読む欄
ISSUE_FIELDS = "state closedAt body"
# Issue ごとの結果（`items` の `result`）
CLOSED, ALREADY, NOT_CLOSED, GATE, REOPENED, FAILED = "closed", "already_closed", "not_closed", "gate", "reopened", "failed"
# 「振り返り:」の行（行頭から。このリポジトリの Issue か PR のコメントの URL）
RETRO_LINE = re.compile(r"^振り返り: https://github\.com/([^/\s]+/[^/\s]+)/(?:issues|pull)/\d+#issuecomment-(\d+)[^\S\n]*$", re.MULTILINE)


def state_path(main_root: Path, record_pr: int, version: str, unit: Optional[str]) -> Path:
    """`.ndf/closing/pr<記録の PR>-<値と単位の SHA-256 の先頭 12 桁>.json`（メインディレクトリの下。担当はパスを指定しない）。"""
    key = hashlib.sha256(json.dumps([version, unit], ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    name = facts.value("ndf-files", STATE_FILE, "path").replace("<pr>", str(int(record_pr))).replace("<key>", key)
    return main_root / facts.value("locations", LOCATION, "path") / name


def read_closed(path: Path) -> list[cd.ClosedEntry]:
    """状態ファイルの閉じた Issue（無ければ空）。読めないか形が違えば `ValueError`（空として続けない）。"""
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [cd.ClosedEntry(int(e["issue"]), str(e["target"]), str(e["closed_at"])) for e in raw["closed"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"状態ファイル {path} を読めない: {exc}") from None


def write_closed(path: Path, entries: Sequence[cd.ClosedEntry]) -> None:
    """状態ファイルを置き換えて書く。保存先のディレクトリには、git に追跡させない `.gitignore`（`*`）を置く。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    ignore = path.parent / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n", encoding="utf-8")
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps({"closed": [e._asdict() for e in entries]}, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class _Run:
    """1 回の打ち込みの文脈。`held` は状態ファイルの Issue、`times` はコメントの URL → 投稿時刻（URL ごとに 1 回だけ照会する）。"""

    hub: GitHub
    args: argparse.Namespace
    conditions: Mapping[str, cd.Condition]
    path: Path
    held: dict[int, cd.ClosedEntry]
    items: dict[int, dict[str, Any]] = field(default_factory=dict)
    gaps: list[dict[str, str]] = field(default_factory=list)
    times: dict[str, Optional[str]] = field(default_factory=dict)

    def put(self, issue: int, outcome: str, reason: str) -> None:
        self.items[issue] = {"issue": issue, "result": outcome, "reason": reason}

    def outcome(self, issue: int) -> Optional[str]:
        return self.items[issue]["result"] if issue in self.items else None

    def save(self) -> None:
        write_closed(self.path, sorted(self.held.values()))


class _Issue(NamedTuple):
    """照会した Issue 1 件。`state` は `OPEN`・`CLOSED`、`closed_at` は閉じた時刻（開いていれば空）。"""

    state: str
    closed_at: str
    body: str


States = Mapping[int, Optional[_Issue]]


def _text(raw: Mapping[str, Any], key: str) -> str:
    value = raw[key] if key in raw else None
    return value if isinstance(value, str) else ""


def _states(hub: GitHub, numbers: Sequence[int]) -> dict[int, Optional[_Issue]]:
    """Issue ごとの状態・閉じた時刻・本文（100 件まで 1 回の照会）。Issue として読めない番号は None。"""
    got = hub.nodes(numbers, "issue", ISSUE_FIELDS) if numbers else {}
    return {n: _Issue(_text(raw, "state"), _text(raw, "closedAt"), _text(raw, "body")) if raw else None for n, raw in got.items()}


def _posted_at(run: _Run, repo: str, comment_id: str) -> Optional[str]:
    url = f"{repo}#{comment_id}"
    if url not in run.times:
        try:
            raw = run.hub.rest("GET", f"/repos/{run.hub.repo}/issues/comments/{comment_id}")
        except GitHubError as exc:
            if not unreadable(exc):
                raise
            raw = None  # 消えたか読めないコメントは数えない
        run.times[url] = raw["created_at"] if isinstance(raw, dict) and isinstance(raw.get("created_at"), str) else None
    return run.times[url]


def _retro_after(run: _Run, body: str, released_at: Optional[str]) -> bool:
    """本文の「振り返り:」の行のどれかが、最後のリリース記録より後に投稿されたこのリポジトリのコメントを指すか。"""
    if released_at is None:
        return False
    for m in RETRO_LINE.finditer(body):
        if m.group(1).lower() != run.hub.repo.lower():
            continue
        at = _posted_at(run, m.group(1), m.group(2))
        if at is not None and at > released_at:
            return True
    return False


def _judge(run: _Run, issue: int, view: Mapping[str, Any], state: _Issue) -> cd.Verdict:
    stage = run.args.stage
    retro = cd.needs_retro(stage, run.conditions) and _retro_after(run, state.body, view.get(record_read.RELEASED_AT))
    return cd.close_verdict(issue, view, run.conditions, stage, retro)


def _close_issue(run: _Run, issue: int, target: str) -> None:
    """閉じて、応答の `closed_at` をすぐ状態ファイルに書き、記録の PR を指すコメントを足す。"""
    hub = run.hub
    raw = hub.rest("PATCH", f"/repos/{hub.repo}/issues/{issue}", {"state": "closed"})
    closed_at = raw.get("closed_at") if isinstance(raw, dict) else None
    run.held[issue] = cd.ClosedEntry(issue, target, closed_at if isinstance(closed_at, str) else "")
    run.save()
    run.put(issue, CLOSED, "閉じる条件を満たした")
    note = f"{run.args.stage} を終えたので閉じる（記録: https://github.com/{hub.repo}/pull/{run.args.pr}）"
    try:
        Publisher(hub).comment(issue, note)
    except GitHubError as exc:
        run.gaps.append({"kind": "comment", "name": f"#{issue}", "reason": f"閉じたが、閉じた理由のコメントを書けない: {exc}"})


def _close_open(run: _Run, view: Mapping[str, Any], m: AcceptanceMap, states: States) -> None:
    """順 2・3。対象の Issue のうち開いているものを判定し、閉じてよいものを閉じる。

    閉じている Issue と状態ファイルの Issue は順 5 で扱う。前の回に閉じた後で人が開き直した Issue を閉じ直すと、
    状態ファイルの `closed_at` が新しい値に置き換わり、順 5 の「後で誰かが開いた」の判定に届かないため。"""
    for n in sorted(m.targets):
        if n in run.held:
            continue
        state = states[n]
        if state is None:
            run.put(n, FAILED, "Issue として読めない")
            continue
        if state.state != "OPEN":
            continue
        try:
            got = _judge(run, n, view, state)
            if got.decided == cd.CLOSE:
                _close_issue(run, n, m.targets[n])
            else:
                run.put(n, GATE if got.decided == cd.ASK else NOT_CLOSED, got.reason)
        except GitHubError as exc:
            run.put(n, FAILED, f"判定か閉じる操作が GitHub の失敗で止まった: {exc}")


def _recheck_closed(run: _Run, view: Mapping[str, Any], m: AcceptanceMap, states: States) -> None:
    """順 5。状態ファイルの Issue を読み直した記録で確かめ直して開き直し、ほかの閉じている対象の Issue を同じ判定にかける。"""
    for n in sorted(set(m.targets) | set(run.held)):
        state = states[n] if states[n] is not None else _Issue("", "", "")
        targeted = n in m.targets
        if n in run.held:
            got = _judge(run, n, view, state) if targeted else None
            closable = got is not None and got.decided == cd.CLOSE
            act = cd.after_close(run.held[n], targeted, closable, state.state, state.closed_at)
            if act == cd.REOPEN:
                why = got.reason if got is not None else "対応の記録の対象から外れた"
                run.hub.rest("PATCH", f"/repos/{run.hub.repo}/issues/{n}", {"state": "open"})
                del run.held[n]
                run.save()
                run.put(n, REOPENED, f"再検証待ち: {why}")
            elif act == cd.REPORT:
                outcome = ALREADY if state.state == "CLOSED" else NOT_CLOSED
                run.put(n, outcome, "このコマンドが閉じた後に開き直されたか閉じ直されたので、触らない")
            elif n not in run.items:
                run.put(n, CLOSED, "前の回で閉じ、確かめ直しても閉じる条件を満たす")
        elif targeted and state.state == "CLOSED":
            got = _judge(run, n, view, state)
            note = "" if got.decided == cd.CLOSE else f"閉じる条件を満たさない（開き直すかは人が決める）: {got.reason}"
            run.put(n, ALREADY, note or "前から閉じていた")


def _tidy_tables(run: _Run, m: AcceptanceMap, states: States, root: Path) -> None:
    """順 6。今閉じている対象の Issue と状態ファイルの Issue の確認の表を、順 4 の記録のコピーで整理する。"""
    numbers = sorted(set(m.targets) | set(run.held))
    closed = [n for n in numbers if (s := states[n]) is not None and s.state == "CLOSED" and run.outcome(n) != REOPENED]
    copies = acceptance_prune.map_copies(m)
    bodies, locks = issue_body.GitHubBodies(run.hub), issue_body.BodyLocks(root)
    for n in closed:
        try:
            acceptance_prune.prune_one(run.hub, bodies, locks, n, copies[n] if n in copies else {})
        except (GitHubError, issue_body.LockError, Timeout) as exc:
            run.gaps.append({"kind": "prune", "name": f"#{n}", "reason": f"確認の表を整理できない（閉じたままにする）: {exc}"})


def _out(run: _Run, conditions: Mapping[str, cd.Condition]) -> dict[str, Any]:
    items = [run.items[n] for n in sorted(run.items)]
    counts = {k: sum(1 for i in items if i["result"] == k) for k in (CLOSED, REOPENED, NOT_CLOSED, GATE, FAILED)}
    summary = (
        f"#{run.args.pr} の値 {run.args.version}: 閉じた {counts[CLOSED]} 件・開き直した {counts[REOPENED]} 件・"
        f"閉じなかった {counts[NOT_CLOSED]} 件・人が決める {counts[GATE]} 件・失敗 {counts[FAILED]} 件{cd.excluded_note(conditions)}"
    )
    outputs = {"conditions": {name: c._asdict() for name, c in conditions.items()}}
    gaps = run.gaps + [{"kind": "issue", "name": f"#{i['issue']}", "reason": i["reason"]} for i in items if i["result"] == FAILED]
    if gaps:
        return result.stopped(TOOL, "incomplete", f"{summary}。打ち直すと続きから進む", items=items, gaps=gaps, outputs=outputs)
    run.path.unlink(missing_ok=True)  # 順 7
    return result.result(TOOL, result.OK, summary, items, outputs=outputs)


def _sequence(run: _Run, view: Mapping[str, Any], m: AcceptanceMap, root: Path) -> dict[str, Any]:
    """順 2〜7。順 4 より後の GitHub の失敗は、状態ファイルを残して `incomplete` で返す。"""
    _close_open(run, view, m, _states(run.hub, sorted(set(m.targets) | set(run.held))))
    select = record_read.Selection(run.args.version, run.args.release, run.args.unit)
    try:
        again, m2 = record_read.read_with_map(run.hub, run.args.pr, select, True, None)  # 順 4
        if m2 is None:
            raise AcceptanceError(f"#{run.args.pr} の対応の記録を読み直せない（消えたか形が変わった）")
        states = _states(run.hub, sorted(set(m2.targets) | set(run.held)))
        _recheck_closed(run, again, m2, states)
    except (GitHubError, AcceptanceError) as exc:
        run.gaps.append({"kind": "recheck", "name": f"#{run.args.pr}", "reason": f"閉じた Issue を確かめ直せない: {exc}"})
        return _out(run, run.conditions)
    _tidy_tables(run, m2, states, root)
    return _out(run, run.conditions)


def close_release(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """設計（分割）の確かめ直しの順 1〜7。"""
    try:
        conditions = cd.conditions_of(flow.close_rules(flow.read_flow(root)), args.require)
    except contracts.ContractError as exc:
        return result.stopped(TOOL, "precondition", f"流れの設定を読めない: {exc}")
    g = Git(root)
    main, remote = g.main_and_remote()
    hub = requirements_cmd.hub_of(g.remote_repo(remote))
    select = record_read.Selection(args.version, args.release, args.unit)
    try:
        view, m = record_read.read_with_map(hub, args.pr, select, True, None)  # 順 1
    except AcceptanceError as exc:
        return result.stopped(TOOL, "precondition", f"{exc}。何も閉じていない")
    if m is None:
        detail = (
            f"#{args.pr} の値 {args.version} に対応の記録が無い。何も閉じていない。この出力を保存し、"
            "records close-check --records と gh issue close の手順で閉じる"
        )
        return result.stopped(TOOL, "not_applicable", detail, outputs=view)
    path = state_path(main, args.pr, args.version, args.unit)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path) + ".lock", timeout=0):
            try:
                held = {e.issue: e for e in read_closed(path)}
            except ValueError as exc:
                return result.stopped(TOOL, "precondition", f"{exc}。中身を確かめてから消して打ち直す")
            return _sequence(_Run(hub, args, conditions, path, held), view, m, root)
    except Timeout:
        return result.stopped(TOOL, "store_in_use", f"同じリリースの close-release が動いている（{path}）。終わってから打ち直す")
    except OSError as exc:
        return result.stopped(TOOL, "precondition", f"状態ファイルの保存先を読み書きできない: {exc}")


def add_close_release(sub: Any) -> None:
    """`records close-release` の引数を登録する。"""
    c = sub.add_parser("close-release")
    c.add_argument("--pr", type=int, required=True, help="記録の PR（リリース記録と対応の記録を持つ PR）の番号")
    record_read.add_selection(c, version_required=True)
    c.add_argument("--stage", required=True, choices=cd.FINAL_STAGES, help="最終工程（閉じる条件 3 の記録の求め方が決まる）")
    c.add_argument("--require", action="store_true", help="リリース後テストの記録が無ければ閉じない")
    c.set_defaults(handler=close_release)
