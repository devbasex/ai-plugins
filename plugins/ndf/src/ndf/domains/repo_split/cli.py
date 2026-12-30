"""サブコマンド `ndf repo-split`: 実装済みの機能を別のリポジトリへ移す作業の、今の段を返し、進みを残す（#7704）。

    ndf repo-split start <番号> --path <パス>... [--target <owner/name>] [--files-only]   # 親の Issue に進みの章を作る
    ndf repo-split status <番号>                                                         # 今の段・抜けている段・次にすること
    ndf repo-split status --target <owner/name> --path <パス>...                          # 記録の無い、途中から始めた分離を調べる
    ndf repo-split done <番号> --condition <条件> --evidence <URL か 1 行>                 # 条件を満たしたと残す
    ndf repo-split done <番号> --skip <段> --reason <理由>                                # 段を飛ばしたと残す
    ndf repo-split undo <番号> --condition <条件> --reason <理由>                          # 満たした記録と、後ろの段の記録を外す

進みは親の Issue の本文の章だけに残す（`progress.py`）ので、別の会話や別のマシンからも同じ続きが返る。書く前に本文を読み直し、
章が読んだ時から変わっていれば書かずに止まる。証拠と理由に秘密らしい値があれば書かずに断り、値は結果に出さない。
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple, Optional

from filelock import Timeout

from ndf import cli
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHub, GitHubError, client
from ndf.adapters.github_pulls import same_repo
from ndf.adapters.secret_lines import ASSIGNED_SECRET, SECRET_VALUE
from ndf.contracts import result
from ndf.core import issue_body, places, tracker
from ndf.domains import tickets
from ndf.domains.repo_split import facts, progress, stages
from ndf.domains.repo_split.progress import Entry, Progress
from ndf.domains.repo_split.stages import Judged, Result, Stage, Standing, Table
from ndf.domains.run.start_conditions import put_section

TOOL = cli.tool_of(__name__)
_REPO = re.compile(r"[\w.-]+/[\w.-]+")
_SIDES = {stages.SOURCE: "移す元", stages.TARGET: "移す先"}


class Refused(Exception):
    """書かずに断る。`kind` は停止理由の種類。"""

    def __init__(self, detail: str, kind: str = "precondition") -> None:
        super().__init__(detail)
        self.kind = kind


@dataclass(frozen=True)
class Desk:
    """読み書きの口。`source` は移す元のリポジトリ、`store` と `locks` は親の Issue の本文。"""

    source: GitHub
    store: issue_body.BodyStore
    locks: issue_body.BodyLocks
    table: Table

    def standing(self, record: Progress) -> Standing:
        return stages.stand(self.table, record.done, record.skipped, facts.survey_repos(self.source, record))

    def read(self, number: int) -> tuple[Optional[str], Optional[Progress]]:
        """親の Issue の章の文と、読んだ記録。章が無ければどちらも None。"""
        section = progress.chapter_of(self.store.read(number))
        return section, None if section is None else progress.parse(section, self.table)

    def recorded(self, number: int) -> tuple[str, Progress]:
        """章の文と記録。章が無ければ、始め方を添えて断る。"""
        section, record = self.read(number)
        if section is None or record is None:
            raise Refused(
                f"Issue {number} の本文に「{progress.HEADING}」の章が無い。"
                f"`ndf repo-split start {number} --target <owner/name> --path <移すパス>` で始める"
            )
        return section, record

    def write(self, number: int, before: Optional[str], record: Progress) -> bool:
        """章を書き、書いたかを返す。`before` は読んだ時の章で、変わっていれば書かずに断る。"""

        def change(body: str) -> str:
            if progress.chapter_of(body) != before:
                raise Refused(
                    "読んだ後に、ほかの会話か人が進みの章を書き換えた。`ndf repo-split status` で読み直してから、もう一度実行する"
                )
            return put_section(body, progress.render(record, self.table), progress.HEADING)

        return issue_body.rewrite(self.store, self.locks, number, change).wrote


def open_desk() -> Desk:
    """今の位置のリポジトリの読み書きの口（テストが差し替える）。"""
    main = places.layout_main_dir(Path.cwd())
    store = issue_body.body_store(main, tickets.ticket_io)
    return Desk(GitHub(Git(main).remote_repo(), client()), store, issue_body.BodyLocks(main), stages.read_stages())


# --- 入力 ---


def _target_name(text: str) -> str:
    if _REPO.fullmatch(text) is None:
        raise ValueError(f"<owner/name> の形でない: {text!r}")
    return text


def _moved_path(text: str) -> str:
    """リポジトリの根からの相対のパス。末尾の `/` は落とす。"""
    path = text.strip().removeprefix("./").rstrip("/")
    if not path or path.startswith("/") or ".." in path.split("/") or re.search(r"[`\r\n]", path):
        raise ValueError(f"リポジトリの根からのパスでない: {text!r}")
    return path


def _safe_line(text: str) -> str:
    """章に書く証拠か理由。空か秘密らしい値なら断る（値は文に出さない）。"""
    line = " ".join(text.split())
    if not line:
        raise Refused("証拠か理由が空", "invalid")
    if SECRET_VALUE.search(line) or ASSIGNED_SECRET.search(line):
        raise Refused("証拠か理由に秘密らしい値がある。値を除き、名前だけを書いて、もう一度実行する", "invalid")
    return line


# --- 結果 ---


class Item(NamedTuple):
    """結果の JSON の `items` の 1 つ。`detail` は調べた条件だけが持つ。"""

    condition: str
    result: str
    by: str
    text: str
    detail: Optional[str]


def _condition_row(judged: Judged) -> dict[str, Any]:
    fact = judged.fact
    row = Item(judged.condition.id, judged.result.value, judged.by, judged.condition.text, None if fact is None else fact.detail)
    return {name: value for name, value in row._asdict().items() if value is not None}


def _split_report(standing: Standing, record: Progress, wrote: bool, lead: str = "") -> dict[str, Any]:
    now = standing.stage
    said = "すべての段が終わった" if now is None else f"今の段は {now.id}（{now.name}）"
    gaps = f"。抜けている段は {'・'.join(map(str, standing.gaps))}" if standing.gaps else ""
    metrics = {
        "stage": None if now is None else now.id,
        "furthest": standing.furthest,
        "gaps": list(standing.gaps),
        "fix_in": standing.fix_in,
        "next": standing.next_text(),
        "target": record.target,
        "paths": list(record.paths),
        "files_only": record.files_only,
        "wrote": wrote,
    }
    summary = f"{lead}{said}{gaps}。移す機能を直すのは{_SIDES[standing.fix_in]}"
    return result.result(TOOL, result.OK, summary, items=[_condition_row(j) for j in standing.judged], metrics=metrics)


# --- 操作 ---


def _merged_start(kept: Progress, args: argparse.Namespace) -> Progress:
    """もうある章に、もう一度実行した `start` を合わせる。省いた引数は、章の値を保つ。"""
    if set(kept.paths) != set(args.path):
        raise Refused("移すパスの違う章がもうある。始め直すなら、人が章を消してから、もう一度実行する")
    if args.target is not None and kept.target is not None and not same_repo(kept.target, args.target):
        raise Refused(f"移す先の違う章がもうある（{kept.target}）。始め直すなら、人が章を消してから、もう一度実行する")
    return replace(kept, target=args.target if kept.target is None else kept.target, files_only=kept.files_only or args.files_only)


def _start_split(desk: Desk, args: argparse.Namespace) -> dict[str, Any]:
    if args.target is not None and same_repo(args.target, desk.source.repo):
        raise Refused("移す先が移す元と同じ", "invalid")
    before, kept = desk.read(args.number)
    if kept is None:
        missing = facts.missing_paths(desk.source, args.path)
        if missing:
            raise Refused(f"移す元 {desk.source.repo} の既定のブランチに無いパス: {'・'.join(missing)}", "invalid")
        record = Progress(args.target, tuple(dict.fromkeys(args.path)), args.files_only)
    else:
        record = _merged_start(kept, args)
    wrote = record != kept and desk.write(args.number, before, record)
    return _split_report(desk.standing(record), record, wrote)


def _show_status(desk: Desk, args: argparse.Namespace) -> dict[str, Any]:
    if args.number is not None:
        if args.target is not None or args.path:
            raise Refused("番号を渡したら、--target と --path は渡さない（章の値を使う）", "invalid")
        _, record = desk.recorded(args.number)
        return _split_report(desk.standing(record), record, False)
    if args.target is None or not args.path:
        raise Refused("親の Issue の番号か、--target と --path の両方を渡す", "invalid")
    record = Progress(args.target, tuple(dict.fromkeys(args.path)))
    try:
        desk.source.of_repo(args.target).rest("GET", f"/repos/{args.target}")
    except GitHubError as exc:
        if exc.status != facts.GONE:
            raise
        raise Refused(f"移す先 {args.target} が見えない（無いか、読む権限が無い）") from exc
    return _split_report(desk.standing(record), record, False)


def _require_before(desk: Desk, standing: Standing, stage: Stage) -> None:
    """`stage` より先に終える段が残っていれば断る。"""
    left = sorted(standing.open_stages & desk.table.before(stage))
    if left:
        named = "・".join(str(n) for n in left)
        raise Refused(f"段 {stage.id} より先に終える段が残っている: {named}。次にすること: {standing.next_text()}")


def _stage_with(table: Table, condition: str) -> Stage:
    stage = table.stage_of(condition)
    if stage is None:
        known = "・".join(c.id for s in table.stages for c in s.conditions)
        raise Refused(f"知らない条件: {condition}（{known} のどれか）", "invalid")
    return stage


def _with_condition(desk: Desk, record: Progress, args: argparse.Namespace) -> tuple[Progress, Standing]:
    """条件を満たした記録。調べた結果が満たさないか、調べられなければ進めない条件なら断る。"""
    if args.evidence is None:
        raise Refused("--condition と一緒に --evidence を渡す", "invalid")
    stage = _stage_with(desk.table, args.condition)
    after = record.finish(args.condition, stage, Entry(date.today().isoformat(), _safe_line(args.evidence)))
    standing = desk.standing(after)
    _require_before(desk, standing, stage)
    judged = standing.of(args.condition)
    if judged.result is not Result.MET:
        why = "" if judged.fact is None else f": {judged.fact.detail}"
        raise Refused(f"条件 {args.condition} を満たしていない{why}")
    return after, standing


def _with_skip(desk: Desk, record: Progress, args: argparse.Namespace) -> tuple[Progress, Standing]:
    """段を飛ばした記録。"""
    if args.reason is None:
        raise Refused("--skip と一緒に --reason を渡す", "invalid")
    stage = desk.table.stage(args.skip)
    if stage is None or not stage.skippable:
        able = "・".join(str(s.id) for s in desk.table.stages if s.skippable)
        raise Refused(f"段 {args.skip} は飛ばせない（飛ばせるのは段 {able}）", "invalid")
    after = record.skip(stage, Entry(date.today().isoformat(), _safe_line(args.reason)))
    standing = desk.standing(after)
    _require_before(desk, standing, stage)
    return after, standing


def _record_done(desk: Desk, args: argparse.Namespace) -> dict[str, Any]:
    before, record = desk.recorded(args.number)
    after, standing = (_with_condition if args.condition is not None else _with_skip)(desk, record, args)
    wrote = after != record and desk.write(args.number, before, after)
    return _split_report(standing, after, wrote)


def _record_undo(desk: Desk, args: argparse.Namespace) -> dict[str, Any]:
    before, record = desk.recorded(args.number)
    stage = _stage_with(desk.table, args.condition)
    after = record.undo(args.condition, stage, desk.table, Entry(date.today().isoformat(), _safe_line(args.reason)))
    wrote = after != record and desk.write(args.number, before, after)
    return _split_report(desk.standing(after), after, wrote, "" if wrote else "外す記録は無かった。")


# --- 引数 ---


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="実装済みの機能を別のリポジトリへ移す作業の、今の段を返し、進みを残す")
    sub = p.add_subparsers(dest="action", required=True)
    number: dict[str, Any] = {"type": tracker.issue_number, "help": "進みを残す、移す元の親の Issue の番号"}
    target: dict[str, Any] = {"type": _target_name, "default": None, "metavar": "OWNER/NAME", "help": "移す先のリポジトリ"}
    path: dict[str, Any] = {
        "type": _moved_path,
        "nargs": "+",
        "action": "extend",
        "metavar": "PATH",
        "help": "移すパス（移す元の根から。繰り返せる）",
    }
    condition = "条件の番号（例: 4a）"

    c = sub.add_parser("start", help="親の Issue に進みの章を作る。同じ中身でもう一度実行しても変わらない")
    c.add_argument("number", **number)
    c.add_argument("--target", **target)
    c.add_argument("--path", required=True, **path)
    c.add_argument("--files-only", action="store_true", help="履歴を移さず、今のファイルだけを移すと残す（人が範囲の承認で決めた後に渡す）")
    c.set_defaults(handler=_start_split)

    c = sub.add_parser("status", help="今の段・抜けている段・次にすること・直すリポジトリを返す。何も書かない")
    c.add_argument("number", nargs="?", default=None, **number)
    c.add_argument("--target", **target)
    c.add_argument("--path", default=[], **path)
    c.set_defaults(handler=_show_status)

    c = sub.add_parser("done", help="条件を満たしたか、段を飛ばしたと残す")
    c.add_argument("number", **number)
    what = c.add_mutually_exclusive_group(required=True)
    what.add_argument("--condition", default=None, help=condition)
    what.add_argument("--skip", type=int, default=None, metavar="STAGE", help="飛ばす段の番号")
    c.add_argument("--evidence", default=None, help="満たした証拠の URL か 1 行（秘密の値は書かない）")
    c.add_argument("--reason", default=None, help="段を飛ばす理由")
    c.set_defaults(handler=_record_done)

    c = sub.add_parser("undo", help="満たした記録を外す。後ろの段の記録も外れる")
    c.add_argument("number", **number)
    c.add_argument("--condition", required=True, help=condition)
    c.add_argument("--reason", required=True, help="外す理由")
    c.set_defaults(handler=_record_undo)
    return p


def _stopped_by(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, Refused):
        return result.stopped(TOOL, exc.kind, str(exc))
    if isinstance(exc, GitHubError):
        return result.stopped(TOOL, "github", str(exc), retry_after=exc.retry_after)
    return result.stopped(TOOL, "precondition", str(exc))


_FAILURES = (Refused, GitHubError, GitError, progress.Unreadable, Timeout, issue_body.LockError, places.PlaceError, *tickets.FAILURES)


def main(argv: list[str]) -> int:
    args = _parser().parse_args(argv)
    handler: Callable[[Desk, argparse.Namespace], dict[str, Any]] = args.handler
    try:
        out = handler(open_desk(), args)
    except _FAILURES as exc:
        out = _stopped_by(exc)
    return result.emit(out)
