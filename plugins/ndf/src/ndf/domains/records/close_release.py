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

管理先が Redmine のリポジトリでは、Issue の代わりにチケットを読み、閉じる・開き直すを理由の注記を持つ状態の変更にする。対応の記録が
無ければ順 1 と順 4 で足す。まとめ用のチケットが閉じていれば、1 行目にある元のチケットの番号を結果に載せる（`_list_sources`）。元の
チケットは閉じない。元の報告の不具合が直ったかは、報告を読んで確かめるまで決まらないためである（#5418）。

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
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional

from filelock import FileLock, Timeout

from ndf import cli, contracts
from ndf.adapters import redmine
from ndf.adapters.git import Git
from ndf.adapters.github import GitHub, GitHubError, unreadable
from ndf.adapters.publish import Publisher
from ndf.contracts import result
from ndf.core import issue_body, places, tracker
from ndf.domains import tickets
from ndf.domains.records import close_decide as cd
from ndf.domains.records import requirements_cmd
from ndf.domains.release import acceptance_ensure, acceptance_prune, record_read
from ndf.domains.release.acceptance_record_decide import AcceptanceError, AcceptanceMap
from ndf.domains.tickets import read as tickets_read
from ndf.domains.tickets import write as tickets_write
from ndf.progress import flow

TOOL = cli.tool_of(f"{__package__}.cli")
# 状態ファイルの行（ファイルの表 `ndf-files`。保存先は表 `locations` の `ndf-closing`）
STATE_FILE = "close-release-state"
# Issue の状態と本文の照会で読む欄
ISSUE_FIELDS = "state closedAt body"
# Issue ごとの結果（`items` の `result`）
CLOSED, ALREADY, NOT_CLOSED, GATE, REOPENED, FAILED = "closed", "already_closed", "not_closed", "gate", "reopened", "failed"
# 「振り返り:」の行（行頭から。このリポジトリの Issue か PR のコメントの URL）
RETRO_LINE = re.compile(r"^振り返り: https://github\.com/([^/\s]+/[^/\s]+)/(?:issues|pull)/\d+#issuecomment-(\d+)[^\S\n]*$", re.MULTILINE)
# まとめ用のチケットの本文の 1 行目（元のチケットの参照を空白か読点で並べる）
SOURCES_LINE = re.compile(r"まとめ[:：](.+)")
# 振り返りの注記の種類と、NDF が書いた注記が持つ識別子の行
RETRO_NOTE, _NOTE_ID = ("retro", re.compile(rf"^{re.escape(issue_body.id_line(''))}\S+$", re.MULTILINE))
# GitHub か Redmine の読み書きの失敗
_FAILURES = (GitHubError, *tickets.FAILURES)


def state_path(cwd: Path, record_pr: int, version: str, unit: Optional[str]) -> Path:
    """`.ndf/closing/pr<記録の PR>-<値と単位の SHA-256 の先頭 12 桁>.json`（メインディレクトリの下。担当はパスを指定しない）。

    保存先（表 `ndf-files` の行 `close-release-state`）は `places` が求めて用意し、git に追跡させない `.gitignore`（`*`）も置く。
    求められない・用意できなければ `places.PlaceError`。
    """
    key = hashlib.sha256(json.dumps([version, unit], ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    template = places.prepare_file(STATE_FILE, cwd)
    return template.with_name(template.name.replace("<pr>", str(int(record_pr))).replace("<key>", key))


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
    """状態ファイルを置き換えて書く。保存先のディレクトリは `state_path` が用意している。"""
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
    # チケットの文脈（管理先が Redmine のとき）と、本文を書く間に上書きした履歴
    ctx: Optional[tickets.TicketsContext] = None
    overwritten: list[tuple[int, Optional[tuple[tracker.Overwrite, ...]]]] = field(default_factory=list)

    @property
    def origin(self) -> str:
        """状態の変更の由来（同じリリースの次の実行で、理由の注記を重ねない）。"""
        return f"release:{self.args.pr}:{self.args.version}:{'' if self.args.unit is None else self.args.unit}"

    @property
    def record_url(self) -> str:
        return f"https://github.com/{self.hub.repo}/pull/{self.args.pr}"

    def ref(self, issue: int) -> str:
        return f"#{issue}" if self.ctx is None else tracker.github_ref(issue)

    def put(self, issue: int, outcome: str, reason: str) -> None:
        self.items[issue] = {"issue": issue, "result": outcome, "reason": reason}

    def outcome(self, issue: int) -> Optional[str]:
        return self.items[issue]["result"] if issue in self.items else None

    def save(self) -> None:
        write_closed(self.path, sorted(self.held.values()))


class _Issue(NamedTuple):
    """照会した Issue かチケット 1 件。`state` は `OPEN`・`CLOSED`、`closed_at` は閉じた時刻（開いていれば空）。`notes` はチケットの注記。"""

    state: str
    closed_at: str
    body: str
    notes: tuple[tracker.Note, ...] = ()


States = Mapping[int, Optional[_Issue]]


def _text(raw: Mapping[str, Any], key: str) -> str:
    value = raw[key] if key in raw else None
    return value if isinstance(value, str) else ""


def _closed_on(found: tracker.Ticket) -> str:
    return "" if found.closed_on is None else str(found.closed_on)


def _ticket_state(ctx: tickets.TicketsContext, number: int) -> Optional[_Issue]:
    """チケットの状態・閉じた時刻・本文・注記。無いチケットは None。"""
    try:
        found = tickets_read.ticket(ctx, number)
    except redmine.RedmineError as exc:
        if exc.kind != redmine.Kind.not_found:
            raise
        return None
    closed_at = _closed_on(found) if found.is_closed else ""
    return _Issue("CLOSED" if found.is_closed else "OPEN", closed_at, found.description, found.notes)


def _states(run: _Run, numbers: Sequence[int]) -> dict[int, Optional[_Issue]]:
    """Issue ごとの状態・閉じた時刻・本文（100 件まで 1 回の照会。チケットは 1 件ずつ読む）。Issue として読めない番号は None。"""
    if run.ctx is not None:
        return {n: _ticket_state(run.ctx, n) for n in numbers}
    hub = run.hub
    got = hub.nodes(numbers, "issue", ISSUE_FIELDS) if numbers else {}
    return {n: _Issue(_text(raw, "state"), _text(raw, "closedAt"), _text(raw, "body")) if raw else None for n, raw in got.items()}


def _posted_at(run: _Run, repo: str, comment_id: str) -> Optional[str]:
    url = f"{repo}#{comment_id}"
    if url not in run.times:
        try:
            raw = run.hub.comment(int(comment_id))
        except GitHubError as exc:
            if not unreadable(exc):
                raise
            raw = None  # 消えたか読めないコメントは数えない
        run.times[url] = raw["created_at"] if isinstance(raw, dict) and isinstance(raw.get("created_at"), str) else None
    return run.times[url]


def _noted_after(notes: Sequence[tracker.Note], released_at: str) -> bool:
    """NDF が書いた種類 `retro` の注記のどれかが、最後のリリース記録より後にあるか。人が目印だけを書き写した注記は数えない。"""
    released = datetime.fromisoformat(released_at)
    for note in notes:
        block = issue_body.decode_block(note.text)
        if block is None or block.kind != RETRO_NOTE or not _NOTE_ID.search(block.text) or not note.created_on:
            continue
        if datetime.fromisoformat(note.created_on) > released:
            return True
    return False


def _retro_after(run: _Run, body: str, released_at: Optional[str], notes: Sequence[tracker.Note] = ()) -> bool:
    """本文の「振り返り:」の行のどれかが、最後のリリース記録より後に投稿されたこのリポジトリのコメントを指すか。

    管理先が Redmine なら本文の行を読まず、チケットの注記 `notes` で決める。"""
    if released_at is None:
        return False
    if run.ctx is not None:
        return _noted_after(notes, released_at)
    for m in RETRO_LINE.finditer(body):
        if m.group(1).lower() != run.hub.repo.lower():
            continue
        at = _posted_at(run, m.group(1), m.group(2))
        if at is not None and at > released_at:
            return True
    return False


def _judge(run: _Run, issue: int, view: Mapping[str, Any], state: _Issue) -> cd.Verdict:
    stage = run.args.stage
    retro = cd.needs_retro(stage, run.conditions) and _retro_after(run, state.body, view.get(record_read.RELEASED_AT), state.notes)
    return cd.close_verdict(issue, view, run.conditions, stage, retro)


def _close_ticket(ctx: tickets.TicketsContext, run: _Run, issue: int, target: str) -> None:
    """理由の注記を付けて完了にし、読み直した `closed_on` をすぐ状態ファイルに書く。照会の後に人が閉じたチケットは預からない。

    送る前に、`closed_at` が空の行を状態ファイルに書く。送信は届いたのに読み直しだけが失敗しても、`_settle_unconfirmed` が後で
    このコマンドの閉じたチケットと見分けられるようにするため。"""
    note = f"{run.args.stage} を終えたので閉じる（記録: {run.record_url}）"
    run.held[issue] = cd.ClosedEntry(issue, target, "")
    run.save()
    if tickets_write.set_status(ctx, issue, "done", run.origin, note).skipped is not None:
        del run.held[issue]
        run.save()
        run.put(issue, ALREADY, "前から閉じていた")
        return
    # 書いた後の読み直しがコピーを置き換えている
    run.held[issue] = cd.ClosedEntry(issue, target, _closed_on(tickets_read.read_copy(ctx, issue)))
    run.save()
    run.put(issue, CLOSED, "閉じる条件を満たした")


def _settle_unconfirmed(run: _Run, states: States) -> None:
    """完了を送った結果をまだ確かめていない状態ファイルの行を、読み直したチケットで確定する。

    閉じていてこの実行の理由の注記があれば、送信は届いているので閉じた時刻を埋める。ほかは届いていないので行を外す（開いていれば
    次の実行で閉じ直し、閉じていれば人が閉じたものとして扱う）。"""
    if run.ctx is None:
        return
    for n in sorted(i for i, entry in run.held.items() if not entry.closed_at):
        state = states[n]
        if state is not None and state.state == "CLOSED" and tickets_write.has_status_note(run.ctx, n, "done", run.origin, state.notes):
            run.held[n] = run.held[n]._replace(closed_at=state.closed_at)
            run.put(n, CLOSED, "閉じる条件を満たした（完了の送信の結果を、読み直して確かめた）")
        else:
            del run.held[n]
        run.save()


def _close_issue(run: _Run, issue: int, target: str) -> None:
    """閉じて、応答の `closed_at` をすぐ状態ファイルに書き、記録の PR を指すコメントを足す。"""
    if run.ctx is not None:
        _close_ticket(run.ctx, run, issue, target)
        return
    hub = run.hub
    raw = hub.rest("PATCH", f"/repos/{hub.repo}/issues/{issue}", {"state": "closed"})
    closed_at = raw.get("closed_at") if isinstance(raw, dict) else None
    run.held[issue] = cd.ClosedEntry(issue, target, closed_at if isinstance(closed_at, str) else "")
    run.save()
    run.put(issue, CLOSED, "閉じる条件を満たした")
    note = f"{run.args.stage} を終えたので閉じる（記録: {run.record_url}）"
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
        except _FAILURES as exc:
            run.put(n, FAILED, f"判定か閉じる操作が {'GitHub' if run.ctx is None else 'Redmine'} の失敗で止まった: {exc}")


def _reopen_issue(run: _Run, issue: int, why: str) -> None:
    """このコマンドが閉じた Issue を開き直し、状態ファイルから外す。"""
    reason = f"再検証待ち: {why}"
    if run.ctx is None:
        run.hub.rest("PATCH", f"/repos/{run.hub.repo}/issues/{issue}", {"state": "open"})
    else:
        tickets_write.set_status(run.ctx, issue, "reopen", run.origin, f"{reason}（記録: {run.record_url}）")
    del run.held[issue]
    run.save()
    run.put(issue, REOPENED, reason)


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
                _reopen_issue(run, n, why)
            elif act == cd.REPORT:
                outcome = ALREADY if state.state == "CLOSED" else NOT_CLOSED
                run.put(n, outcome, "このコマンドが閉じた後に開き直されたか閉じ直されたので、触らない")
            elif n not in run.items:
                run.put(n, CLOSED, "前の回で閉じ、確かめ直しても閉じる条件を満たす")
        elif targeted and state.state == "CLOSED":
            got = _judge(run, n, view, state)
            note = "" if got.decided == cd.CLOSE else f"閉じる条件を満たさない（開き直すかは人が決める）: {got.reason}"
            run.put(n, ALREADY, note or "前から閉じていた")


def _umbrella_sources(ctx: tickets.TicketsContext, umbrella: int, body: str) -> list[int]:
    """まとめ用のチケットの本文の 1 行目にある元のチケットの番号。まとめ用でなければ空。読めない参照は `RefError`。"""
    found = SOURCES_LINE.fullmatch(body.split("\n", 1)[0].strip())
    if found is None:
        return []
    numbers = (tracker.parse_ref(ref, ctx.cfg) for ref in re.split(r"[\s、,]+", found.group(1).strip()) if ref)
    return [n for n in dict.fromkeys(numbers) if n != umbrella]


def _list_sources(ctx: tickets.TicketsContext, run: _Run, targets: Mapping[int, str], states: States) -> None:
    """閉じているまとめ用のチケットの結果に、直ったかを確かめてから閉じる元のチケットの番号を足す。元のチケットは読まず、閉じない。

    自分も対象の元のチケットは、自分の判定の結果が出ているので載せない。"""
    for umbrella, state in sorted(states.items()):
        if state is None or state.state != "CLOSED" or run.outcome(umbrella) not in (CLOSED, ALREADY):
            continue
        try:
            numbers = [n for n in _umbrella_sources(ctx, umbrella, state.body) if n not in targets]
        except tracker.RefError as exc:
            run.gaps.append({"kind": "sources", "name": run.ref(umbrella), "reason": f"1 行目の元のチケットの一覧を読めない: {exc}"})
            continue
        if numbers:
            item = run.items[umbrella]
            names = "・".join(run.ref(n) for n in numbers)
            reason = f"{item['reason']}。元のチケット {names} は閉じていない。報告の不具合が直ったことを確かめてから閉じる"
            run.items[umbrella] = {**item, "reason": reason, "numbers": numbers}


def _tidy_tables(run: _Run, m: AcceptanceMap, states: States, root: Path) -> None:
    """順 6。今閉じている対象の Issue と状態ファイルの Issue の確認の表を、順 4 の記録のコピーで整理する。"""
    numbers = sorted(set(m.targets) | set(run.held))
    closed = [n for n in numbers if (s := states[n]) is not None and s.state == "CLOSED" and run.outcome(n) != REOPENED]
    copies = acceptance_prune.map_copies(m)
    place, locks = acceptance_prune.table_place(root, run.hub), issue_body.BodyLocks(root)
    for n in closed:
        try:
            got = acceptance_prune.prune_one(place, locks, n, copies[n] if n in copies else {})
            run.overwritten.append((n, got.overwritten))
        except (*_FAILURES, issue_body.LockError, Timeout) as exc:
            run.gaps.append({"kind": "prune", "name": run.ref(n), "reason": f"確認の表を整理できない（閉じたままにする）: {exc}"})


def _out(run: _Run, conditions: Mapping[str, cd.Condition]) -> dict[str, Any]:
    items = [run.items[n] for n in sorted(run.items)]
    counts = {k: sum(1 for i in items if i["result"] == k) for k in (CLOSED, REOPENED, NOT_CLOSED, GATE, FAILED)}
    summary = (
        f"#{run.args.pr} の値 {run.args.version}: 閉じた {counts[CLOSED]} 件・開き直した {counts[REOPENED]} 件・"
        f"閉じなかった {counts[NOT_CLOSED]} 件・人が決める {counts[GATE]} 件・失敗 {counts[FAILED]} 件{cd.excluded_note(conditions)}"
    )
    extra = issue_body.overwrite_extra(run.overwritten)
    outputs: dict[str, Any] = {"conditions": {name: c._asdict() for name, c in conditions.items()}}
    if "outputs" in extra:
        outputs.update(extra["outputs"])
    extra["outputs"] = outputs
    gaps = run.gaps + [{"kind": "issue", "name": run.ref(i["issue"]), "reason": i["reason"]} for i in items if i["result"] == FAILED]
    if gaps:
        return result.stopped(TOOL, "incomplete", f"{summary}。もう一度実行すると続きから進む", items=items, gaps=gaps, **extra)
    run.path.unlink(missing_ok=True)  # 順 7
    return result.result(TOOL, result.OK, summary, items, **extra)


def _sequence(run: _Run, view: Mapping[str, Any], m: AcceptanceMap, root: Path) -> dict[str, Any]:
    """順 2〜7。順 4 より後の GitHub と Redmine の失敗は、状態ファイルを残して `incomplete` で返す。"""
    try:
        states = _states(run, sorted(set(m.targets) | set(run.held)))
    except tickets.FAILURES as exc:
        return result.stopped(TOOL, "precondition", f"チケットを読めない。何も閉じていない: {exc}")
    _settle_unconfirmed(run, states)
    _close_open(run, view, m, states)
    select = record_read.Selection(run.args.version, run.args.release, run.args.unit)
    try:
        again, m2 = record_read.read_with_map(run.hub, run.args.pr, select, True, None, acceptance_ensure.ensure_of(root, run.hub))  # 順 4
        if m2 is None:
            raise AcceptanceError(f"#{run.args.pr} の対応の記録を読み直せない（消えたか形が変わった）")
        states = _states(run, sorted(set(m2.targets) | set(run.held)))
        _settle_unconfirmed(run, states)
        _recheck_closed(run, again, m2, states)
        if run.ctx is not None:
            _list_sources(run.ctx, run, m2.targets, states)
    except (*_FAILURES, AcceptanceError) as exc:
        run.gaps.append({"kind": "recheck", "name": f"#{run.args.pr}", "reason": f"閉じた Issue を確かめ直せない: {exc}"})
        return _out(run, run.conditions)
    _tidy_tables(run, m2, states, root)
    return _out(run, run.conditions)


def _closing_context(main: Path) -> tickets.TicketsContext:
    """チケットを閉じる文脈。キーが無ければ、対応の記録があっても閉じられないので `CopyUnavailable`。"""
    if not redmine.held_key():
        raise tracker.CopyUnavailable(
            f"チケットを閉じるには API キーが必要（環境変数 {redmine.KEY_ENV} を入れて起動した会話で打つ{redmine.keyed_start_hint()}）"
        )
    return tickets.context_of(main)


def close_release(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """設計（分割）の確かめ直しの順 1〜7。"""
    try:
        conditions = cd.conditions_of(flow.close_rules(flow.read_flow(root)), args.require)
    except contracts.ContractError as exc:
        return result.stopped(TOOL, "precondition", f"流れの設定を読めない: {exc}")
    g = Git(root)
    hub = requirements_cmd.hub_of(g.remote_repo())
    select = record_read.Selection(args.version, args.release, args.unit)
    main = tracker.redmine_main(root)
    try:
        view, m = record_read.read_with_map(hub, args.pr, select, True, None, acceptance_ensure.ensure_of(root, hub))  # 順 1
        ctx = None if main is None else _closing_context(main)
    except (*tickets.FAILURES, AcceptanceError) as exc:
        command = exc.command if isinstance(exc, AcceptanceError) else None
        return result.stopped(TOOL, "precondition", f"{exc}。何も閉じていない", next=command)
    if m is None and ctx is not None:
        return result.stopped(TOOL, "precondition", f"#{args.pr} に値 {args.version} のリリース記録が無い。何も閉じていない")
    if m is None:
        detail = (
            f"#{args.pr} の値 {args.version} に対応の記録が無い。何も閉じていない。この出力を保存し、"
            "records close-check --records と gh issue close の手順で閉じる"
        )
        return result.stopped(TOOL, "not_applicable", detail, outputs=view)
    try:
        path = state_path(root, args.pr, args.version, args.unit)
    except places.PlaceError as exc:
        return result.stopped(TOOL, exc.kind, f"状態ファイルの保存先を用意できない: {exc.detail}")
    try:
        with FileLock(str(path) + ".lock", timeout=0):
            try:
                held = {e.issue: e for e in read_closed(path)}
            except ValueError as exc:
                return result.stopped(TOOL, "precondition", f"{exc}。中身を確かめてから消して打ち直す")
            return _sequence(_Run(hub, args, conditions, path, held, ctx=ctx), view, m, root)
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
