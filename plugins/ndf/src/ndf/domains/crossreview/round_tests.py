"""ラウンドテスト: 差分に関連するテストを機械で選んで手元で実行し、落ちたら修正担当に直させて記録を作る（#4850 の決定 5・6）。

- 選び方は cross-refactoring と同じ `ndf.testing.related`（変えたテストはそれ自身、Python のソースはそれを import するテスト、
  どの言語でも名前の対応するテスト）。同じ差分なら毎回同じファイルとコマンドになり、修正担当の AI は範囲を選ばない（条件 15）
- 選んだファイルは設定の suite の `scope_command` に当てて実行する。`test.ci.only` が真でも実行し、suite の全体を実行する
  `command` は実行しない（条件 14）
- 設定（`test.suites`・`test.env_allow`）はマージ先のコミットから読み、PR の HEAD と作業場所の設定は読まない
- フォークの PR と、書き込みの権限の無い作者の PR はコマンドを起動しない（`may_run_locally`）。子のプロセスへ渡す環境変数は
  既定の一覧と `test.env_allow` で絞る（`slots.allowed_env`）
- 実行の結果のうち、記録（`rounds[].tests`）には成否と終了コードだけを残し、出力は修正担当への入力にだけ渡す

`drive` を import しない。必要な値は `TestRun` で受ける。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf import identity
from ndf.adapters import git, github
from ndf.contracts import limits
from ndf.domains.crossrefactor import verify
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.settings import DriveStopped
from ndf.testing import declared, means, related, scoped, slots

# テストの修正を試す回数の方針（contracts/limits/cross-review.test-fix-attempts.json）
FIX_ATTEMPTS = "cross-review.test-fix-attempts"
# テスト 1 回の上限の方針（cross-refactoring の検証と同じ方針を引く）
RUN_POLICY = verify.RUN_POLICY
# シェルがコマンドを起動できなかったときに返す終了コード（126 は実行できない、127 は見つからない）
NOT_LAUNCHED = (126, 127)
# 修正担当へ渡す出力の末尾の行数
OUTPUT_TAIL = 80
PROJECT_FILE = f"{identity.FIXED_WORDS['ndf_settings_dir']}/{declared.PROJECT_FILE}"
# bash の組み込み（`compgen -b`）と予約語（`compgen -k`）。先頭の語がこれなら始める前に確かめない
SHELL_WORDS = frozenset(
    ". : [ alias bg bind break builtin caller cd command compgen complete compopt continue declare dirs disown echo enable "
    "eval exec exit export false fc fg getopts hash help history jobs kill let local logout mapfile popd printf pushd pwd "
    "read readarray readonly return set shift shopt source suspend test times trap true type typeset ulimit umask unalias "
    "unset wait if then else elif fi case esac for select while until do done in function time { } ! [[ ]] coproc".split()
)
# 先頭の語がシェルの展開・引用・構文の文字を含めば、展開の前の文字列では確かめない
SHELL_CHARS = frozenset("$`'\"\\~*?[();&|<>")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")

PASSED, FAILED, NONE, UNRUNNABLE, NOT_RUN = fin.TEST_PASSED, fin.TEST_FAILURE, fin.TEST_NONE, fin.TEST_UNRUNNABLE, fin.TEST_NOT_RUN
# 信用しない作者の PR を表す語（テストの記録の欄の名前と、静的解析の結果）と、利用者への文
UNTRUSTED, UNTRUSTED_NOTE = (
    "untrusted",
    "PR の作者に書き込みの権限が無いか、フォークの PR なので、関連するテストを手元で実行していない。テストは CI に任せる",
)


class _Config(Protocol):
    worktree: Path


class TestRun(Protocol):
    """ラウンドテストが読み書きする 1 回の起動の値（`drive._Run`）。`suites`・`env_allow` はマージ先から読んだ設定、
    `local_ok` は `may_run_locally` の結果。"""

    cfg: _Config
    g: git.Git
    warnings: list[str]
    suites: Any
    env_allow: Sequence[str]
    local_ok: bool


@dataclass(frozen=True)
class Selection:
    """選んだテスト。`files` は選んだテストのファイルの全体（辞書順）、`runs` はそのうち `scope_command` に当てたコマンド、
    `unrunnable` は手元で実行する手段の無いテストのファイル、`unmapped` は対応するテストが無かったファイルの数、
    `carried` は前の記録から引き継いだファイル、`unreadable` は読めなかったテストのファイル。"""

    runs: tuple[scoped.ScopedRun, ...]
    files: tuple[str, ...]
    unrunnable: tuple[str, ...]
    unmapped: int
    carried: tuple[str, ...]
    unreadable: tuple[str, ...] = ()


@dataclass(frozen=True)
class Executed:
    """コマンド 1 つの結果。`code` は時間切れなら None、`reused` は前の記録の成功を使って実行しなかったか。`output` は出力の末尾
    （修正担当への入力。記録には残さない）。"""

    suite: str
    command: str
    files: tuple[str, ...]
    head: str
    code: Optional[int]
    passed: bool
    reused: bool
    output: str = ""
    # 静的解析の違反か（テストの失敗と見分ける）
    lint: bool = False

    def as_json(self) -> dict[str, Any]:
        return {
            "suite": self.suite, "command": self.command, "files": list(self.files), "head": self.head,
            "code": self.code, "passed": self.passed, "reused": self.reused,
        }  # fmt: skip


class NotRun(Exception):
    """テストを実行できなかった（`cause` は `wait_timeout`・`infra_wait`・`deps_missing`）。`done` は `execute` が止まるまでに
    終えたコマンドの結果（選んだ順の先頭から）、`record` は `run_round_tests` が付ける `not_run` の記録。"""

    def __init__(self, cause: str, command: str, detail: str):
        self.cause = cause
        self.command = command
        self.detail = detail
        self.done: tuple[Executed, ...] = ()
        self.record: Optional[dict[str, Any]] = None
        super().__init__(f"{command}: {detail}")


# --- 設定と実行条件 ----------------------------------------------------------------------


def may_run_locally(cross_repo: bool, permission: Optional[str]) -> bool:
    """フォークでなく、作者の権限が書き込みを含む PR だけ手元で実行してよい（権限を読めなければ None で、実行しない）。

    権限は REST の `collaborators/{login}/permission` の `permission`（maintain は write で返る。`github.WRITE_PERMISSIONS`）。
    """
    return not cross_repo and permission in github.WRITE_PERMISSIONS


def _test_section(raw: Optional[bytes]) -> Mapping[str, Any]:
    """`test` のセクション。ファイルが無ければ空。JSON でなければ `ValueError`（扱いは呼ぶ側が決める）。"""
    if raw is None:
        return {}
    data = json.loads(raw)
    test = data.get("test") if isinstance(data, dict) else None
    return test if isinstance(test, dict) else {}


class Approved(NamedTuple):
    """マージ先のコミットから採ったラウンドテストの設定（`test.suites`・`test.env_allow`）と、作業場所の `HEAD` の `test.suites`
    がそれと違うか。`HEAD` の設定が JSON でなく比べられなければ `differs` は None。"""

    suites: Any
    env_allow: tuple[str, ...]
    differs: Optional[bool]


def approved_tests(g: git.Git, base: str) -> Approved:
    """マージ先のコミット `base` と作業場所の `HEAD` の設定を 1 回の Git の起動で読み、採る設定を返す（#5108 の決定 1 の (3)）。

    `env_allow` は子へ渡す変数の名前（文字列でない要素と空の文字列は除く。設定に無ければ空）。`differs` が真か None なら
    呼び出し元が `warnings` に載せる。マージ先の設定を読めないか JSON でなければ `DriveStopped("precondition")`。
    """
    try:
        blobs = g.blobs(f"{base}:{PROJECT_FILE}", f"HEAD:{PROJECT_FILE}")
    except git.GitError as exc:
        raise DriveStopped("precondition", f"マージ先の {PROJECT_FILE} を読めない: {exc}") from None
    try:
        approved = _test_section(blobs[0])
    except ValueError as exc:
        raise DriveStopped("precondition", f"マージ先 {base} の {PROJECT_FILE} が JSON でない: {exc}") from None
    try:
        head: Optional[Mapping[str, Any]] = _test_section(blobs[1])
    except ValueError:
        head = None  # HEAD の設定が JSON でなければ比べられない
    raw = approved.get("env_allow")
    env_allow = tuple(n for n in raw if isinstance(n, str) and n) if isinstance(raw, list) else ()
    differs = None if head is None else approved.get("suites") != head.get("suites")
    return Approved(approved.get("suites"), env_allow, differs)


def approved_test(g: git.Git, base: str) -> Mapping[str, Any]:
    """マージ先のコミット `base` の `test` セクション（ファイルが無ければ空）。読めなければ `DriveStopped("precondition")`。

    静的解析の設定（`test.suites` の `kind: lint`・`test.lint_*`）をマージ先から読むための薄い関数で、作業場所の設定は読まない。
    """
    try:
        blob = g.blobs(f"{base}:{PROJECT_FILE}")[0]
    except git.GitError as exc:
        raise DriveStopped("precondition", f"マージ先の {PROJECT_FILE} を読めない: {exc}") from None
    try:
        return _test_section(blob)
    except ValueError as exc:
        raise DriveStopped("precondition", f"マージ先 {base} の {PROJECT_FILE} が JSON でない: {exc}") from None


def settings_hash(suites: Any, env_allow: Sequence[str] = ()) -> str:
    """マージ先から読んだ `test.suites`（と `test.env_allow`）の設定の内容のハッシュ。作業場所の設定は読まない。"""
    rows = [s for s in suites if isinstance(s, Mapping)] if isinstance(suites, list) else []
    digest = means.suites_digest(rows)
    if not env_allow:
        return digest
    return hashlib.sha256(json.dumps([digest, sorted(env_allow)]).encode("utf-8")).hexdigest()


# --- 選ぶ ----------------------------------------------------------------------------------


def select(work: Path, g: git.Git, start: str, head: str, carried: Sequence[str], suites: Any) -> Selection:
    """`<start>..<head>` で変わったファイルと引き継いだファイルから、テストのファイルとコマンドを決める。

    選んだファイルと引き継いだファイルのうち、もう追跡されていないもの（消したテスト）は外す（存在しないファイルを
    コマンドに入れない）。引き継いだファイルは、選ぶファイルと同じく `related.is_collected` が偽のもの（`conftest.py` などの
    テストでない補助のファイル）も外す（#5121）。git の誤りは `DriveStopped("precondition")`。
    """
    try:
        changed = [p for p in g.run("diff", "--name-only", "--no-renames", start, head, "--").splitlines() if p]
        tracked = [p for p in g.run("ls-files", "-z").split("\0") if p]
    except git.GitError as exc:
        raise DriveStopped("precondition", f"関連するテストを選べない（{start}..{head}）: {exc}") from None
    picked = related.picked_in(work, changed, tracked)
    known = set(tracked)
    kept = {f for f in carried if f in known and related.is_collected(f)}
    files = sorted({f for f in picked.files if f in known} | kept)
    runs, rest = scoped.scoped_runs(suites, files)
    unrunnable = tuple(f for f in rest if related.is_test_file(f))
    return Selection(tuple(runs), tuple(files), unrunnable, len(picked.unmapped), tuple(sorted(kept)), picked.unreadable)


# --- 実行する --------------------------------------------------------------------------------


def launchable(command: str, path_env: str, cwd: Optional[Path] = None) -> Optional[str]:
    """起動できない理由。シェルが展開する先頭の語・環境変数の指定・組み込みと予約語は確かめずに None（起動の結果で判定する）。

    `/` を含まない名前は `path_env` の `PATH` で探し、`/` を含むパスは実行の権限を確かめる（相対のパスは `cwd` から）。
    """
    try:
        words = shlex.split(command)
    except ValueError:  # noqa: NDF401 利用者の入力: 切り出せないコマンドは確かめずにシェルの判定へ任せる
        return None
    raw = command.split()
    if not words or not raw:
        return None
    first = raw[0]
    if ASSIGNMENT.match(first) or SHELL_CHARS.intersection(first) or first in SHELL_WORDS:
        return None
    if "/" not in first:
        return None if shutil.which(first, path=path_env) else f"コマンド {first} が PATH に無い"
    target = Path(first) if cwd is None or Path(first).is_absolute() else cwd / first
    return None if os.access(target, os.X_OK) else f"{first} が無いか、実行の権限が無い"


def _record_list(record: Mapping[str, Any], key: str) -> list[Any]:
    """記録の並びの値（並びでなければ空。前の記録は状態ファイルから読むので形を確かめる）。"""
    value = record.get(key)
    return value if isinstance(value, list) else []


def _record_strings(record: Mapping[str, Any], key: str) -> list[str]:
    """記録の並びの値のうち文字列の要素だけ。"""
    return [v for v in _record_list(record, key) if isinstance(v, str)]


def _files_of_row(row: Any) -> list[str]:
    return _record_strings(row, "files") if isinstance(row, Mapping) else []


def _passed_before(previous: Iterable[Mapping[str, Any]], head: str, digest: str, command: str) -> bool:
    for record in previous:
        if record.get("settings") != digest:
            continue
        for row in _record_list(record, "runs"):
            if isinstance(row, Mapping) and row.get("head") == head and row.get("command") == command and row.get("passed") is True:
                return True
    return False


def _output_tail(done: subprocess.CompletedProcess[str]) -> str:
    lines = f"{done.stdout}{done.stderr}".splitlines()
    return "\n".join(lines[-OUTPUT_TAIL:])


def _run_selected(run: TestRun, item: scoped.ScopedRun, head: str, env: Mapping[str, str], timeout: float) -> Executed:
    reason = launchable(item.command, env["PATH"] if "PATH" in env else os.defpath, run.cfg.worktree)
    if reason is not None:
        raise NotRun("deps_missing", item.command, reason)
    try:
        done = slots.run_command(item.command, run.cfg.worktree, timeout, suites=run.suites, env=env)
    except slots.Stopped as exc:
        raise NotRun(exc.cause, item.command, exc.summary()) from None
    except subprocess.TimeoutExpired:  # 上限を超えたテストは落ちたとして修正担当へ渡す
        return Executed(item.suite, item.command, item.files, head, None, False, False, f"{timeout:.0f} 秒の上限を超えた")
    except OSError as exc:
        raise NotRun("deps_missing", item.command, f"起動できない（{type(exc).__name__}: {exc}）") from None
    if done.returncode in NOT_LAUNCHED:
        raise NotRun("deps_missing", item.command, f"シェルが終了コード {done.returncode} を返した（起動できない）")
    return Executed(item.suite, item.command, item.files, head, done.returncode, done.returncode == 0, False, _output_tail(done))


def execute(run: TestRun, sel: Selection, head: str, digest: str, previous: Sequence[Mapping[str, Any]]) -> list[Executed]:
    """選んだコマンドを 1 つずつテストのスロットで実行する。同じ HEAD・設定・コマンドで成功した記録が `previous`（`rounds[].tests`
    の並び）にあれば実行せずに再利用する。実行できなければ `NotRun`（止まるまでに終えたコマンドの結果を `done` に持つ）。
    `head` は作業場所の今の HEAD。"""
    env = slots.allowed_env(os.environ, allow=run.env_allow)
    timeout = limits.seconds(RUN_POLICY)
    out: list[Executed] = []
    for item in sel.runs:
        if _passed_before(previous, head, digest, item.command):
            out.append(Executed(item.suite, item.command, item.files, head, 0, True, True))
            continue
        try:
            out.append(_run_selected(run, item, head, env, timeout))
        except NotRun as exc:
            exc.done = tuple(out)
            raise
    return out


# --- 記録 ----------------------------------------------------------------------------------


def tests_status(executed: Sequence[Executed], sel: Selection) -> str:
    """決定 6 の表の上から順に `status` を決める（`not_run` はここへ来ない）。"""
    if any(not e.passed for e in executed):
        return FAILED
    if sel.runs:
        return PASSED
    return UNRUNNABLE if sel.unrunnable else NONE


def _selected(previous: Mapping[str, Any]) -> set[str]:
    """前の記録で選んだテストのファイル（`runs[]` のファイル・`unrunnable`・`carried`）。"""
    rows = {f for row in _record_list(previous, "runs") for f in _files_of_row(row)}
    return rows | {f for k in ("unrunnable", "carried") for f in _record_strings(previous, k)}


def carried_of(previous: Optional[Mapping[str, Any]], digest: str) -> list[str]:
    """前のラウンドテストの記録から、次のラウンドへ引き継ぐテストのファイル（辞書順）。

    設定が同じなら、落ちたコマンドのファイルと `not_run` のときの選んだファイル。設定が違えば、選んだファイルのすべて
    （`runs[]` のファイル・`unrunnable`・`carried`）。
    """
    if not previous:
        return []
    if previous.get("settings") != digest:
        return sorted(_selected(previous))
    rows = _record_list(previous, "runs")
    if previous.get("status") == NOT_RUN:
        carried = set(_record_strings(previous, "carried"))
        return sorted({f for row in rows for f in _files_of_row(row)} | carried)
    return sorted({f for row in rows if not (isinstance(row, Mapping) and row.get("passed") is True) for f in _files_of_row(row)})


@dataclass(frozen=True)
class _At:
    """記録の位置: テストの範囲の起点・テストした HEAD・設定のハッシュ。"""

    start: str
    head: str
    digest: str


def _record(at: _At, sel: Selection, status: str, runs: Sequence[Mapping[str, Any]], attempts: int) -> dict[str, Any]:
    return {
        "from": at.start, "head": at.head, "settings": at.digest, UNTRUSTED: False, "status": status, "runs": list(runs),
        "carried": list(sel.carried), "unmapped": sel.unmapped, "unrunnable": list(sel.unrunnable), "fix_attempts": attempts,
    }  # fmt: skip


def _warn(run: TestRun, sel: Selection) -> None:
    if sel.unrunnable:
        run.warnings.append(f"手元で実行する手段が設定に無いテストのファイル: {', '.join(sel.unrunnable)}")
    if sel.unmapped:
        run.warnings.append(f"変えたファイルのうち {sel.unmapped} 件に対応するテストが無い")
    if sel.unreadable:
        run.warnings.append(f"読めないテストのファイルを名前の対応だけで選んだ: {', '.join(sel.unreadable)}")


def _untrusted(run: TestRun, at: _At, sel: Selection) -> dict[str, Any]:
    """手元で実行しない PR の記録。選んだファイルはすべて `unrunnable` に入れる。"""
    closed = Selection((), sel.files, sel.files, sel.unmapped, sel.carried, sel.unreadable)
    run.warnings.append(UNTRUSTED_NOTE)
    _warn(run, closed)
    return {**_record(at, closed, UNRUNNABLE if sel.files else NONE, [], 0), UNTRUSTED: True}


def _not_run(exc: NotRun, at: _At, sel: Selection, attempts: int) -> NotRun:
    """`not_run` の記録を付けた `NotRun`。止まる前に終えたコマンドはその結果で残し（同じ HEAD で打ち直したときに成功を
    再利用できる）、止まったコマンドと、まだ実行していないコマンドは未実行で残す。"""
    rest = sel.runs[len(exc.done) :]
    rows = [e.as_json() for e in exc.done] + [Executed(i.suite, i.command, i.files, at.head, None, False, False).as_json() for i in rest]
    exc.record = {**_record(at, sel, NOT_RUN, rows, attempts), "cause": exc.cause}
    return exc


def run_round_tests(
    run: TestRun,
    start: str,
    carried: Sequence[str],
    fix: Callable[[Sequence[Executed]], bool],
    previous: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """選ぶ → 実行する → 落ちれば `fix` で直させて選び直す、を `cross-review.test-fix-attempts` まで回し、`rounds[].tests` の
    記録を返す。`fix` が偽を返せば（修正担当が結果を書かない・HEAD を進めない・送れない）その回も数えて `failed` で返す。
    実行できなければ `not_run` の記録を付けた `NotRun` を送る。`previous` は同じ PR の前のテストの記録（成功の再利用に使う）。
    """
    digest = settings_hash(run.suites, run.env_allow)
    limit = int(limits.value(FIX_ATTEMPTS, "count"))
    attempts, earlier, keep = 0, list(previous), list(carried)
    while True:
        at = _At(start, run.g.rev_parse("HEAD"), digest)
        sel = select(run.cfg.worktree, run.g, start, at.head, keep, run.suites)
        if not run.local_ok:
            return _untrusted(run, at, sel)
        try:
            executed = execute(run, sel, at.head, digest, earlier)
        except NotRun as exc:
            raise _not_run(exc, at, sel, attempts) from None
        status = tests_status(executed, sel)
        record = _record(at, sel, status, [e.as_json() for e in executed], attempts)
        if status != FAILED or attempts >= limit:
            _warn(run, sel)
            return record
        failed = [e for e in executed if not e.passed]
        attempts += 1
        if not fix(failed):
            _warn(run, sel)
            return {**record, "fix_attempts": attempts}
        earlier.append(record)
        keep = sorted(set(keep) | {f for e in failed for f in e.files})
