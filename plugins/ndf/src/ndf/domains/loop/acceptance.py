"""`ndf loop acceptance` のサブコマンド: 受け入れ条件の確認の区分を Issue の本文へ記録する・読む・照らす（#2144・#1682・#4735）。

    ndf loop acceptance record  --issue <N> --run <実行を指す値> --criteria-digest <条件一覧のハッシュ値>
                                [--pre-merge '<条件の番号>=<手段>']... [--post-release <条件の番号>]...
    ndf loop acceptance show    --issue <N>... --run <実行を指す値>
    ndf loop acceptance show    --issue <N>... --release <記録の PR> --version <値> [--unit <単位>] --records <records の出力> [--out <ディレクトリ>]
    ndf loop acceptance check   --issue <N>... --run <実行を指す値> [--mode <モード>]
                                [--criteria '<Issue>:<条件の番号>']... [--criteria-digest '<Issue>:<条件一覧のハッシュ値>']... | --no-criteria
    ndf loop acceptance new-run

- 受け入れ条件は要求仕様書（`ndf.core.requirements_docs.find`）から読み、記録は要求仕様書の番号の Issue の本文の、`--run` で指した
  実行と要求仕様書のパスの組の表に書く。行は条件のハッシュ値を持ち、文を直した条件の行は数えない
- record: 条件を確かめたときの条件一覧のハッシュ値（`--criteria-digest`）が今と違えば、何も書かずに `check_failed`。書き換えは
  Issue ごとのロックの中で読み・書き・読み直し、消されていれば上限まで当て直す（`ndf.core.issue_body.rewrite`）
- check: 記録の無い条件が残れば、条件ごとの欠け（gaps）を付けて incomplete で止まる。`--criteria` に組のある Issue は
  その条件だけを照らし、その Issue の `--criteria-digest` が要る。`--no-criteria` と `--mode legacy-refactor` は何も読まずに ok
- show --release: 本番へ入れた要求仕様書と、リリースの対応の記録のコピーの区分を返す（`acceptance_release.show_release`）
- new-run: 手で作業する担当のための、実行を指す値を発行する（打つたびに違う値）

本文の読み書きは打った場所（`--cwd`）のリモートの GitHub に対して行う。管理先が Redmine のリポジトリでは、チケットの本文に対して行う
（#5418）。API キーを持たないプロセス（worker）の record は、本文を書かずに手元に記録し（`save_pending`）、show と check はそれを重ねて
読む。手元の記録は、キーを持つプロセスが次にそのチケットの確認を読み書きするときに本文へ書く（`flush_pending`）。規則は `acceptance_decide` が持つ。
"""

from __future__ import annotations

import argparse
import json
import re
import secrets
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional

from filelock import FileLock

from ndf import cli
from ndf.adapters import git, github, launch_records, redmine
from ndf.contracts import limits, result
from ndf.core import acceptance_port, branch_strategy, issue_body, requirements_docs, tracker
from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import DIGEST_CHARS, Criterion, Doc, RequirementsError, needs_requirements
from ndf.domains import tickets
from ndf.domains.loop import acceptance_decide as acc
from ndf.domains.loop import acceptance_release
from ndf.domains.records import requirements_cmd
from ndf.domains.tickets import read as tickets_read

# 結果の tool は親のサブコマンド `ndf loop` の名前
TOOL = cli.tool_of(f"{__package__}.cli")
# 書いた後の読み直しで自分の記録がそろわないときに当て直す回数の方針（contracts/limits/）
REAPPLY = "loop.acceptance-reapply"
# 実行を指す値と条件一覧のハッシュ値の形
_HEX = re.compile(rf"[0-9a-f]{{{DIGEST_CHARS}}}")


def _hub(cwd: Path) -> github.GitHub:
    return github.GitHub(git.Git(cwd).remote_repo(), github.client())


def read_body(cwd: Path, issue: int) -> str:
    """Issue の本文（GitHub から読む）。テストが差し替える。"""
    return issue_body.GitHubBodies(_hub(cwd)).read(issue)


def read_bodies(cwd: Path, issues: Sequence[int]) -> dict[int, str]:
    """Issue ごとの本文。1 件は `read_body`、2 件以上は 1 回の GraphQL のクエリ（`github.graphql-batch` 件ごと）でまとめて読む。

    まとめた Issue の数だけ GitHub を呼ばない（#3908 の r1-8）。読めない Issue があれば `AcceptanceError`。管理先が Redmine なら
    チケットの本文（キーが無ければコピー）に手元の記録を重ねた文を返す（`ticket_bodies`）。
    """
    main = tracker.redmine_main(cwd)
    if main is None and len(issues) == 1:
        return {issues[0]: read_body(cwd, issues[0])}
    got = issue_body.GitHubBodies(_hub(cwd)).read_many(issues) if main is None else ticket_bodies(main, issues)
    unread = sorted(n for n, body in got.items() if body is None)
    if unread:
        raise acc.AcceptanceError(f"{'Issue' if main is None else 'チケット'} {', '.join(f'#{n}' for n in unread)} の本文を読めない")
    return {n: body for n, body in got.items() if body is not None}


# --- 手元の確認の記録（管理先が Redmine で、キーを持たないプロセスの record。#5418） ---


class PendingRecord(NamedTuple):
    """まだ本文へ書いていない record 1 回分（`acc.recorded_body` へ渡す引数）。キーもチケットの本文も持たない。"""

    run: str
    path: str
    criteria: tuple[Criterion, ...]
    pre_merge: dict[int, str]
    post_release: tuple[int, ...]

    def applied(self, body: str) -> str:
        return acc.recorded_body(body, self.run, self.path, self.criteria, self.pre_merge, self.post_release)

    def as_row(self, ident: str) -> dict[str, Any]:
        row = self._asdict()
        row.update(id=ident, criteria=[c._asdict() for c in self.criteria])
        return row

    @classmethod
    def of(cls, row: Mapping[str, Any]) -> "PendingRecord":
        raw = cls(**{name: row[name] for name in cls._fields})
        pre = {int(n): means for n, means in raw.pre_merge.items()}  # JSON のキーは文字列になる
        return raw._replace(criteria=tuple(Criterion(**c) for c in raw.criteria), pre_merge=pre, post_release=tuple(raw.post_release))


def _pending_file(ctx: tickets.TicketsContext, issue: int) -> Path:
    path = tickets_read.pending_path(ctx, issue)
    if path is None:
        raise tracker.ConfigError("環境変数 REDMINE_SERVER も issues.redmine.url も無い（手元の確認の記録の保存先を決められない）")
    return path


@contextmanager
def _pending_lock(ctx: tickets.TicketsContext, issue: int) -> Iterator[Path]:
    """手元の記録のファイルの、番号ごとのロック。読む間と書き換える間だけ持つ（Redmine へ書く間は持たない）。"""
    path = _pending_file(ctx, issue)
    tickets_read.owner_only_dir(ctx, *path.parent.relative_to(ctx.state).parts)
    lock = ctx.state / f"acceptance-{path.parent.name}-{int(issue)}.lock"
    with FileLock(str(lock), timeout=issue_body.body_lock_wait()):
        yield path


def save_pending(main: Path, issue: int, entry: PendingRecord) -> None:
    """record 1 回分を手元に足す。"""
    with _pending_lock(tickets.context_of(main), issue) as path:
        launch_records.write_row(path, entry.as_row(secrets.token_hex(8)))


def pending_records(main: Path, issue: int) -> list[PendingRecord]:
    """手元の記録（足した順）。無ければ空。"""
    return [PendingRecord.of(row) for row in launch_records.whole_rows(_pending_file(tickets.context_of(main), issue))]


def flush_pending(main: Path, issue: int) -> issue_body.Rewritten:
    """手元の記録を足した順に当てた本文を 1 回で書き、書けた行だけを手元から除く（キーを持つプロセスが呼ぶ）。

    書く間に足された行は残り、次の呼び出しで書く。書けなければ例外のまま返し、何も除かない。
    書く間の人の編集を上書きしたら、`acceptance_port` がコマンドの結果に載せる。"""
    ctx = tickets.context_of(main)
    with _pending_lock(ctx, issue) as path:
        rows = launch_records.whole_rows(path)
    if not rows:
        return issue_body.Rewritten("", False, True)

    def change(body: str) -> str:
        for row in rows:
            body = PendingRecord.of(row).applied(body)
        return body

    got = issue_body.rewrite(issue_body.body_store(main, tickets.ticket_io), issue_body.BodyLocks(main), issue, change)
    acceptance_port.note_overwrites(issue, got.overwritten)
    written = {row["id"] for row in rows}
    with _pending_lock(ctx, issue) as path:
        left = [row for row in launch_records.whole_rows(path) if row["id"] not in written]
        tickets_read.write_owner_only(path, "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in left))
    return got


def ticket_bodies(main: Path, issues: Sequence[int]) -> dict[int, Optional[str]]:
    """チケットごとの本文に、手元の記録を重ねた文。redmine-cli を使えれば、先に手元の記録を本文へ書く。Redmine に無いチケットは None。

    `ndf/__main__.py` が `acceptance_port` に差し込み、リリースの対応の記録を作る処理も同じ読み方をする。"""
    if redmine.available():
        for n in issues:
            flush_pending(main, n)
    got = issue_body.body_store(main, tickets.ticket_io).read_many(issues)
    return {n: None if body is None else _with_records_on_hand(main, n, body) for n, body in got.items()}


def _with_records_on_hand(main: Path, issue: int, body: str) -> str:
    for entry in pending_records(main, issue):
        body = entry.applied(body)
    return body


def write_body(cwd: Path, issue: int, body: str) -> None:
    """Issue の本文を書き換える。テストが差し替える。"""
    issue_body.GitHubBodies(_hub(cwd)).write(issue, body)


def find_docs(cwd: Path, issues: Sequence[int], base: Optional[str]) -> dict[int, Doc]:
    """Issue ごとの要求仕様書（`requirements_docs.find`）。起点を省けば設定のスプリントの PR のマージ先。テストが差し替える。"""
    root = git.Git(cwd).toplevel()
    g = git.Git(root)
    remote = g.remote()
    if base is None:
        try:
            base = branch_strategy.load(root).pr_target("sprint")
        except branch_strategy.StrategyError as exc:
            raise RequirementsError("precondition", f"ベースブランチを決められない: {exc.reason}。--base を渡す") from None
    docs = requirements_docs.find(issues, root=root, git=g, repo=g.remote_repo(remote), base=base, remote=remote)
    return {doc.issue: doc for doc in docs}


@dataclass(frozen=True)
class _Bodies:
    """`read_body`・`write_body` を本文の保存先（`issue_body.BodyStore`）にする。"""

    cwd: Path

    def read(self, number: int) -> str:
        return read_body(self.cwd, number)

    def write(self, number: int, body: str) -> None:
        write_body(self.cwd, number, body)


def _items(checks: dict[int, acc.Check], tag: str = "") -> list[dict[str, Any]]:
    return [
        {"kind": "criterion", "name": f"{tag}{n}", "result": c.kind, **({"means": c.means} if c.means else {})}
        for n, c in sorted(checks.items())
    ]


def _gaps(left: Sequence[Criterion], tag: str = "") -> list[dict[str, Any]]:
    return [{"kind": "criterion", "name": f"{tag}{c.number}", "reason": f"確認の区分の記録が無い: {c.text}"} for c in left]


def _doc_stop(exc: RequirementsError) -> dict[str, Any]:
    # 結果のコントラクトは、gaps を incomplete の停止にだけ許す
    gaps: dict[str, Any] = {"gaps": exc.gaps} if exc.cause == "incomplete" else {}
    return result.stopped(TOOL, exc.cause, exc.detail, **gaps)


def _digest_pairs(criteria: Sequence[Criterion]) -> list[tuple[int, str]]:
    return [(c.number, c.digest) for c in criteria]


def _check_run(run: str) -> None:
    if not _HEX.fullmatch(run):
        raise acc.AcceptanceError(
            f"--run は {DIGEST_CHARS} 桁の 16 進で渡す（`ndf loop acceptance new-run` か `ndf progress show` の値）: {run!r}"
        )


def _same_digest(doc: Doc, given: str) -> None:
    """条件を確かめたときの条件一覧のハッシュ値が今と違えば `check_failed`（並び替わると同じ番号が別の条件を指す）。"""
    if given != doc.criteria_digest:
        detail = (
            f"#{doc.issue} の条件一覧のハッシュ値が、渡した {given} と今の {doc.criteria_digest}（{doc.path}）で違う。"
            "条件を確かめ直して打ち直す"
        )
        raise RequirementsError("check_failed", detail)


def parse_pre_merge(values: list[str]) -> dict[int, str]:
    """`<番号>=<手段>` の並びを {番号: 手段} にする。形が違えば `AcceptanceError`。"""
    out: dict[int, str] = {}
    for v in values:
        num, sep, means = v.partition("=")
        if not sep or not num.strip().isdigit() or not means.strip():
            raise acc.AcceptanceError(f"--pre-merge は '<条件の番号>=<手段>' で渡す: {v!r}")
        out[int(num)] = means.strip()
    return out


def reapply_limit() -> int:
    """当て直す回数。"""
    return int(limits.value(REAPPLY, "count"))


def _unsettled(body: str, key: tuple[str, str], rows: dict[int, acc.Check], want: dict[int, Optional[acc.Check]]) -> list[int]:
    """本文の表で、今回書いた記録（`want`）とそろわない条件の番号。"""
    have = inputs.counted(inputs.read_tables(body).get(key), [(n, row.version) for n, row in rows.items()])
    return [n for n in sorted(want) if have.get(n) != want[n]]


def _unsettled_stop(issue: int, left: list[int], checks: dict[int, acc.Check], extra: Mapping[str, Any]) -> dict[str, Any]:
    """当て直しても記録が本文にそろわなかったときの incomplete の停止結果。"""
    gaps = [{"kind": "criterion", "name": f"{issue}:{n}", "reason": "書いた記録が本文から消され続けた"} for n in left]
    detail = f"#{issue}: 当て直しを {reapply_limit()} 回しても条件 {left} の記録が本文にそろわない（ロックの外の書き手が上書きしている）"
    return result.stopped(TOOL, "incomplete", detail, items=_items(checks), gaps=gaps, **extra)


def _record(a: argparse.Namespace) -> dict[str, Any]:
    _check_run(a.run)
    pre = parse_pre_merge(a.pre_merge)
    if not pre and not a.post_release:
        raise acc.AcceptanceError("--pre-merge か --post-release を 1 つ以上渡す")
    try:
        doc = find_docs(a.cwd, [a.issue], a.base)[a.issue]
        _same_digest(doc, a.criteria_digest)
    except RequirementsError as exc:
        return _doc_stop(exc)
    rows = acc.new_rows(doc.criteria, pre, a.post_release)
    # 今回書く行を単独の表から読み戻した値。読み戻し同士で比べるので、手段の表記の変換（リテラルの `<br>` が改行に戻るなど）が
    # あっても書き直さない（#3886 の r1-1）
    want = acc.read_back(a.run, doc.path, rows)
    lost = sorted(n for n, c in want.items() if c is None)
    if lost:
        raise acc.AcceptanceError(f"条件 {lost} の記録が表から読み戻せない（手段に `—` だけを渡していないか）")
    key = (a.run, doc.path)
    main = tracker.redmine_main(a.cwd)
    if main is not None and not redmine.available():
        save_pending(main, a.issue, PendingRecord(a.run, doc.path, tuple(doc.criteria), pre, tuple(a.post_release)))
        summary = f"#{a.issue}: 手元に記録した（実行 {a.run} / {doc.path}。{len(rows)} 件。redmine-cli を使える会話が次に本文へ書く）"
        return result.result(TOOL, result.OK, summary, _items({n: c for n, c in want.items() if c is not None}))
    if main is not None:
        flush_pending(main, a.issue)
    got = issue_body.rewrite(
        _Bodies(a.cwd) if main is None else issue_body.body_store(main, tickets.ticket_io),
        issue_body.BodyLocks(a.cwd),
        a.issue,
        lambda body: acc.recorded_body(body, a.run, doc.path, doc.criteria, pre, a.post_release),
        verify=lambda body: not _unsettled(body, key, rows, want),
        retries=reapply_limit(),
    )
    extra = issue_body.overwrite_extra([(a.issue, got.overwritten)])
    checks = inputs.counted(inputs.read_tables(got.body).get(key), _digest_pairs(doc.criteria))
    if not got.settled:
        # ロックの外の書き手が古い本文で上書きし続けた
        return _unsettled_stop(a.issue, _unsettled(got.body, key, rows, want), checks, extra)
    pre_n = sum(c.kind == acc.PRE_MERGE for c in checks.values())
    state = "記録した" if got.wrote else "変更なし"
    summary = f"#{a.issue}: {state}（実行 {a.run} / {doc.path}。マージ前 {pre_n} 件・リリース後 {len(checks) - pre_n} 件）"
    return result.result(TOOL, result.OK, summary, _items(checks), **extra)


def _show(a: argparse.Namespace) -> dict[str, Any]:
    if a.release is not None:
        return acceptance_release.show_release(a)
    _check_run(a.run)
    try:
        docs = find_docs(a.cwd, a.issue, a.base)
    except RequirementsError as exc:
        return _doc_stop(exc)
    bodies = read_bodies(a.cwd, a.issue)
    items = [acc.doc_item(doc, inputs.read_tables(bodies[n]).get((a.run, doc.path)), a.run) for n, doc in docs.items()]
    counted = sum(len(i["checks"]) for i in items)
    return result.result(TOOL, result.OK, f"要求仕様書 {len(items)} 本・実行 {a.run} の記録 {counted} 件", items)


def _issue_pair(flag: str, v: str, issues: list[int], value: re.Pattern[str]) -> tuple[int, str]:
    issue, sep, rest = v.partition(":")
    if not sep or not issue.strip().isdigit() or not value.fullmatch(rest.strip()):
        raise acc.AcceptanceError(f"{flag} は '<Issue>:<値>' で渡す: {v!r}")
    if int(issue) not in issues:
        raise acc.AcceptanceError(f"{flag} の Issue #{int(issue)} は --issue に無い: {v!r}")
    return int(issue), rest.strip()


def parse_criteria(values: list[str], issues: list[int]) -> dict[int, set[int]]:
    """`<Issue>:<条件>` の並びを {Issue: {条件の番号}} にする。形が違うか渡した Issue に無ければ `AcceptanceError`。"""
    out: dict[int, set[int]] = {}
    for v in values:
        issue, num = _issue_pair("--criteria", v, issues, re.compile(r"[0-9]+"))
        out.setdefault(issue, set()).add(int(num))
    return out


def parse_digests(values: list[str], issues: list[int]) -> dict[int, str]:
    """`<Issue>:<条件一覧のハッシュ値>` の並びを {Issue: ハッシュ値} にする。形が違うか渡した Issue に無ければ `AcceptanceError`。"""
    return dict(_issue_pair("--criteria-digest", v, issues, _HEX) for v in values)


def _check_one(
    doc: Doc, table: Optional[inputs.RunTable], wanted: set[int]
) -> tuple[list[Criterion], list[Criterion], dict[int, acc.Check]]:
    """1 本の要求仕様書の (照らす条件, 記録の無い条件, 記録)。`wanted` が空ならすべての条件を照らし、空でなければ 3 つとも
    `wanted` の番号に絞る。"""
    missing = sorted(wanted - {c.number for c in doc.criteria})
    if missing:
        raise acc.AcceptanceError(f"--criteria の条件 {missing} は #{doc.issue} の要求仕様書（{doc.path}）の受け入れ条件に無い")
    found = [c for c in doc.criteria if not wanted or c.number in wanted]
    checks = inputs.counted(table, _digest_pairs(found))
    return found, [c for c in found if c.number not in checks], checks


def _check(a: argparse.Namespace) -> dict[str, Any]:
    _check_run(a.run)
    where = ", ".join(f"#{n}" for n in a.issue)
    if a.no_criteria:
        return result.result(TOOL, result.OK, f"{where}: 確かめる受け入れ条件が無い（--no-criteria）")
    if a.mode is not None and not needs_requirements(a.mode):
        return result.result(TOOL, result.OK, f"{where}: モード {a.mode} は要求仕様書を持たず、突き合わせるものが無い")
    wanted = parse_criteria(a.criteria, a.issue)
    digests = parse_digests(a.criteria_digest, a.issue)
    lacking = sorted(set(wanted) - set(digests))
    if lacking:
        listed = "・".join(f"#{n}" for n in lacking)
        raise acc.AcceptanceError(f"--criteria で条件を絞る {listed} の --criteria-digest '<Issue>:<条件一覧のハッシュ値>' が無い")
    try:
        docs = find_docs(a.cwd, a.issue, a.base)
        for issue, given in digests.items():
            _same_digest(docs[issue], given)
    except RequirementsError as exc:
        return _doc_stop(exc)
    return _checked(a, docs, wanted, where)


def _checked(a: argparse.Namespace, docs: dict[int, Doc], wanted: dict[int, set[int]], where: str) -> dict[str, Any]:
    # Issue 1 つ・--criteria なしは名前を条件の番号だけにする。それ以外は名前に Issue を付ける
    prefixed = len(a.issue) > 1 or bool(wanted)
    found: list[Criterion] = []
    gaps: list[dict[str, Any]] = []
    items: list[dict[str, Any]] = []
    bodies = read_bodies(a.cwd, a.issue)
    for issue in a.issue:
        doc = docs[issue]
        table = inputs.read_tables(bodies[issue]).get((a.run, doc.path))
        each, left, checks = _check_one(doc, table, wanted.get(issue, set()))  # noqa: NDF502 利用者の入力: --criteria を渡さなかった Issue は条件で絞らない
        tag = f"{issue}:" if prefixed else ""
        found += each
        gaps += _gaps(left, tag)
        items += _items(checks, tag)
    if not found:
        return result.result(TOOL, result.OK, f"{where} の要求仕様書に受け入れ条件が無く、照らすものが無い")
    if not gaps:
        return result.result(TOOL, result.OK, f"{where}: 受け入れ条件 {len(found)} 件のすべてに確認の区分がある（実行 {a.run}）", items)
    detail = (
        f"{where}: 受け入れ条件 {len(found)} 件のうち {len(gaps)} 件に実行 {a.run} の確認の区分の記録が無い（要求の手動確認が残っている）"
    )
    return result.stopped(TOOL, "incomplete", detail, items=items, gaps=gaps)


def _new_run(a: argparse.Namespace) -> dict[str, Any]:
    run = secrets.token_hex(DIGEST_CHARS // 2)
    return result.result(
        TOOL, result.OK, f"実行を指す値 {run} を発行した。この作業の record と check の --run に渡す", outputs={"run": run}
    )


def add_parsers(sub: Any) -> None:
    """`ndf loop` のサブコマンドの並びへ `acceptance` を足す。"""
    p = sub.add_parser("acceptance", help="受け入れ条件の確認の区分を記録する・読む・照らす")
    inner = p.add_subparsers(dest="acceptance_command", required=True)
    r = inner.add_parser("record", help="条件ごとの区分（マージ前 / リリース後）と手段を本文へ書く")
    r.set_defaults(handler=_record)
    r.add_argument("--issue", type=int, required=True, help="要求仕様書の番号の Issue")
    r.add_argument(
        "--criteria-digest", required=True, help="条件を確かめたときの条件一覧のハッシュ値（ndf records requirements show の値）"
    )
    r.add_argument("--pre-merge", action="append", default=[], help="'<条件の番号>=<手段（テスト名・実行したコマンド）>'")
    r.add_argument("--post-release", action="append", type=int, default=[], help="リリースの後でしか確かめられない条件の番号")
    s = inner.add_parser("show", help="本文の記録か、本番へ入れた内容の対応の記録を読む")
    s.set_defaults(handler=_show)
    s.add_argument("--issue", action="append", type=int, required=True, help="読む Issue（繰り返せる）")
    where = s.add_mutually_exclusive_group(required=True)
    where.add_argument("--run", help="実行を指す値（12 桁の 16 進）。Issue の本文の表を読む")
    requirements_cmd.add_release_options(s, where, "その対応の記録のコピーと本番へ入れた要求仕様書を読む")
    s.add_argument("--records", default=None, help="--release と一緒に、直前に保存した release-steps records の出力のファイル")
    s.add_argument("--out", type=Path, default=None, help="--release で読んだ要求仕様書の本文の出力先ディレクトリ（権限は 0600）")
    c = inner.add_parser("check", help="記録の無い受け入れ条件があれば incomplete で止まる")
    c.set_defaults(handler=_check)
    c.add_argument("--issue", action="append", type=int, required=True, help="照らす Issue（繰り返せる）")
    c.add_argument("--mode", default=None, help="工程の入力のモード。legacy-refactor なら突き合わせずに ok を返す")
    c.add_argument(
        "--criteria-digest", action="append", default=[], help="'<Issue>:<条件一覧のハッシュ値>'。--criteria で条件を絞る Issue に要る"
    )
    only = c.add_mutually_exclusive_group()
    only.add_argument("--criteria", action="append", default=[], help="'<Issue>:<条件の番号>'。その Issue はこの条件だけを照らす")
    only.add_argument(
        "--no-criteria",
        action="store_true",
        help="受け入れ条件を持たないレビュー単位では、記録を確認せずに ok を返す。--criteria と同時には指定できない",
    )
    for name in ("record", "show", "check"):
        if name != "show":
            inner.choices[name].add_argument("--run", required=True, help="実行を指す値（12 桁の 16 進）")
        inner.choices[name].add_argument(
            "--base", default=None, help="要求仕様書を読む起点のベースブランチ（既定は設定のスプリントの PR のマージ先）"
        )
    inner.add_parser("new-run", help="手で作業するときの実行を指す値を発行する").set_defaults(handler=_new_run)
    pr = inner.add_parser("prune", help="閉じた Issue の本文から確認の表を消す（対応の記録にコピーの無い表はコメントへ残す）")
    pr.set_defaults(handler=acceptance_release.prune)
    pr.add_argument("--issue", action="append", type=int, required=True, help="閉じた Issue（繰り返せる）")
    whence = pr.add_mutually_exclusive_group(required=True)
    requirements_cmd.add_release_options(pr, whence, "その対応の記録のコピーと同じ表を消し、ほかはコメントへ残してから消す")
    whence.add_argument(
        "--no-release", action="store_true", help="リリース記録の無い実行（デプロイを飛ばした実行）。表をすべてコメントへ残してから消す"
    )
