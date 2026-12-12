"""`ndf route lint` の本体: 設定の静的解析の suite（`kind: lint`）を push の前に手元で打ち、合否を結果 JSON にする（#5007）。

    ndf route lint --result <結果 JSON のファイル> --log-dir <回のディレクトリの保存先> --causes-log <同じ原因の記録>

- 打つ順は 3 つ: 止める suite を設定の順に 1 回ずつ → 上限を超えた止める suite だけを 1 回打ち直す → 止めない suite
  （`test.lint_advisory_suites`）を 1 回ずつ。終了コード 127 の suite は飛ばし（判定は CI に任せる）、止めない suite の落ちは `ok`。
- suite 1 本の上限は `test.lint_suite_seconds`（無ければ `route.lint`）。ステップ全体の上限（`supervise.run-step`）から
  取り置きを引いた期限までの残りに合わせて縮める。
- 打つたびに `--log-dir` の下の番号つきのディレクトリへ suite ごとの出力と結果の写し（`lint.json`）を残す。落ちている間は
  新しいものから `keep_runs()` 個、`ok` の回にはその回のほかを消す。消すのは NDF が作った回のディレクトリ（`RUN_MARK` のあるもの）だけ。
- `ok` の回は合格の記録（`passed/<キーの sha256>.json`: 木の id・上限・suite の並びと回のディレクトリ）をキーごとのファイルに残す。
  別の PR の記録で消えない。作業場所に未コミットの変更が無く、キー（子へ渡す環境の決め方 `env_policy` を含む）が同じなら、suite を打たずに合格の回の結果を使う（決定 8）。
- SIGTERM を受けたら、動いている suite のプロセスの組へ猶予なしで SIGKILL を送ってから終わる。追跡の記録（回のディレクトリの
  `running.json`）はオーナー（作業場所と親のプロセス）を持つ。残った組は次の回の最初に、同じ作業場所で親が終わった回の組だけを、
  ホスト・OS の起動時刻・PID の名前空間・組の先頭の起動時刻で前の回の組と確かめたときに止める。確かめられなければ止まる
  （オーナーの無い旧版の `<log-dir>/running.json` も同じ）。
  親が動いている回と別の作業場所の回は止めない。
- suite の出力・コマンド・名前は、ログ・結果 JSON・状態のファイルへ書く前に認証情報を伏せる。合格の記録は名前とコマンドの
  HMAC を持つ。HMAC のキーは `--log-dir` の、この利用者だけが読み書きできるファイル（`lint_secret.HMAC_KEY_FILE`）にだけ置く（キーの無いハッシュは総当たりで戻せる）。
- `ndf route lint` が suite へ渡す環境は `slots.allowed_env` で絞る。追加の変数はリモートの既定ブランチの `test.env_allow` だけが許す。
- `--result` と `passed.json` は、NDF の書いたファイルで書き込めるときだけ消すか置き換える。`--result` は lint の結果
  （`metrics.lint`）に限る。`--causes-log` と `running.json` も、NDF の記録と確かめられたものだけを消す。

結果 JSON を標準出力へ 1 行で出す。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from filelock import FileLock, Timeout

from ndf import cli, identity
from ndf.adapters.git import Git, GitError
from ndf.adapters.run_log import redact_output
from ndf.contracts import limits, result
from ndf.contracts.exit_codes import OK
from ndf.core.plan import steps
from ndf.core.route import lint_pending, lint_steps, local_tests
from ndf.core.route.lint_pending import Pending
from ndf.core.route.lint_pending import load_mapping as _load_mapping
from ndf.core.route.lint_pending import clear_causes
from ndf.core.route.lint_pending import remove_quietly as _remove_quietly
from ndf.core.route.lint_pending import replaceable as _replaceable
from ndf.core.route import lint_secret
from ndf.core.route.lint_group import (  # noqa: F401 再公開
    EXACT,
    ACTIVE_FILE,
    RUN_MARK,
    RUNNING_FILE,
    UNREADABLE,
    WALL,
    GroupProbe,
    Guard,
    Identify,
    Leftover,
    find_leftover,
    leader_start,
    leftover_action,
    machine_identity,
    owned_run_dirs,
    parent_owner,
    process_identity,
    run_dirs,
    run_protected,
    running_file,
    stop_groups,
    stop_on_sigterm,
)
from ndf.core.route.lint_secret import read_secret, stamp_digest, stamp_secret
from ndf.testing import declared, means, scoped, slots

TOOL = cli.tool_of(__package__)
# 打ち切った suite の組を止める猶予の上限の設定の名前
STOP_POLICY = slots.STOP_TEST
# コマンドが見つからない終了コード（シェル）
NOT_FOUND_EXIT = 127
# 合格の記録はキー（木の id と設定）ごとのファイル `passed/<キーの sha256>.json`。別の PR の記録で消えない
STAMP_DIR = "passed"
# `lock_dir` の排他ロックのファイル（`log_dir` の直下）
LOCK_FILE = ".ndf-lint.lock"
RESULT_COPY = "lint.json"
# lint の結果に付ける `metrics` の項目（`--result` を消す・置き換える前に、ほかのサブコマンドの結果と見分ける）
LINT_METRIC = "lint"

Runner = Callable[..., subprocess.CompletedProcess[str]]
Probe = Callable[[Path], Optional[str]]
# 子へ渡してよい追加の環境変数の名前を、作業ブランチの外の承認済みの設定から読む関数
Allow = Callable[[Path], Sequence[str]]


@dataclass(frozen=True)
class Ran:
    """suite 1 本の結果。`exit_code` は上限を超えたときと飛ばしたときは None。"""

    suite: str
    command: str
    position: int = 0
    exit_code: Optional[int] = None
    passed: bool = False
    timed_out: bool = False
    skipped: bool = False
    skipped_by: Optional[str] = None
    advisory: bool = False
    reason: str = ""
    log: Optional[str] = None
    seconds: float = 0.0
    limit: Optional[float] = None
    capped: bool = False
    retried: bool = False
    first_seconds: float = 0.0
    # 初回に suite の上限で時間切れになったが、ステップ全体の期限までに時間が残らず打ち直せなかった
    unretried: bool = False


@dataclass(frozen=True)
class Session:
    """suite を打つ場所と道具: 作業場所・回のディレクトリ・設定の suite の記述（重さの判定に渡す）・起動と時計の関数・子へ渡す環境。

    `env` は `slots.allowed_env` で絞った環境（None なら `run_command` が親の環境をすべて渡すので、呼ぶ側は必ず絞って渡す）。
    """

    cwd: Path
    run_dir: Path
    declared: Sequence[Mapping[str, object]]
    runner: Runner
    clock: Callable[[], float] = time.monotonic
    env: Optional[Mapping[str, str]] = None


@dataclass(frozen=True)
class Key:
    """記録と比べるキー: 木の id・上限の秒・設定の順の suite の名前とコマンドの HMAC の組の並び・子へ渡す環境の決め方（`env_policy`）。"""

    tree: str
    timeout: float
    suites: tuple[tuple[str, str], ...]
    env: str


@dataclass(frozen=True)
class Reused:
    """使える合格: 合格の回のディレクトリと、その回で落ちたか上限を超えた止めない suite の名前。"""

    run_dir: Path
    advisory_failed: tuple[str, ...]


def step_budget() -> float:
    """suite を打ってよい期限までの秒: ステップ全体の上限から取り置きを引く。0 より小さければ 0。

    取り置きは、打ち切った suite の回収の猶予（`procs.stop-test`）と、起動と結果の書き出しの分（`route.lint` の `margin`）の和。
    """
    spare = limits.seconds(STOP_POLICY) + limits.value(means.LINT_POLICY, "margin")
    return max(0.0, limits.seconds(steps.RUN_STEP_LIMIT) - spare)


def keep_runs() -> int:
    """落ちている間に残す回のディレクトリの数（同じ原因の上限で止まるまでに同じ原因で落ちる回の数。`route.lint` の `count`）。"""
    return int(limits.value(means.LINT_POLICY, "count"))


def log_path(run_dir: Path, index: int, name: str) -> Path:
    """出力のファイルのパス（`<番号 2 桁>-<名前>.log`）。名前の `/`・`\\`・NUL と先頭の `.` は `_` にする。番号で名前の衝突を避ける。"""
    safe = name.replace("/", "_").replace("\\", "_").replace("\0", "_")
    if safe.startswith("."):
        safe = "_" + safe[1:]
    return run_dir / f"{index:02d}-{safe}.log"


@contextmanager
def lock_dir(log_dir: Path, within: Optional[float] = None) -> Iterator[None]:
    """`log_dir` の排他ロック。前の回の確かめと実行ディレクトリの割り当て（登録）・間引き・合格の記録の更新の間だけ取る
    （残った組の終了の待ちと suite の実行の間は取らない）。入れ子に取らない。`within` 秒で取れなければ `filelock.Timeout`
    （`OSError`）。省けば取れるまで待つ。"""
    log_dir.mkdir(parents=True, exist_ok=True)
    timeout = -1 if within is None or math.isinf(within) else max(0.0, within)
    with FileLock(log_dir / LOCK_FILE, timeout=timeout, fallback_to_soft=False, preserve_lock_file=True):
        yield


def next_run_dir(log_dir: Path, owner: Optional[Mapping[str, Any]] = None) -> Path:
    """既にある番号の最大に 1 を足した 3 桁の番号のディレクトリを作り、NDF が作ったことを示すファイル（`RUN_MARK`）を置いて返す。

    `owner`（作業場所と親のプロセス）があれば `RUN_MARK` に書く（`prune_runs` が動いている回を消さないために読む）。
    """
    found = run_dirs(log_dir)
    run_dir = log_dir / f"{(found[-1][0] if found else 0) + 1:03d}"
    run_dir.mkdir(parents=True)
    mark = run_dir / RUN_MARK
    mark.touch(exist_ok=False)
    if owner is not None:
        mark.write_text(json.dumps(owner) + "\n", encoding="utf-8")
    return run_dir


def prune_runs(log_dir: Path, keep: Sequence[Path], *, limit: Optional[int]) -> None:
    """NDF が作った回のディレクトリを消す。`limit` が None なら `keep` 以外すべて、数なら新しい順にその数と `keep` を残す。

    合格の記録が指す回（新しい順に `keep_runs()` 個の記録）と、別の親が動かしているか追跡の記録の組が残りうる回
    （`run_protected`）は、どちらの場合も消さない。`RUN_MARK` の無い番号の名前のディレクトリは、利用者のものとして数えず
    消さない。消せなければ残す。消した回を指す合格の記録も消す。呼ぶ側が `lock_dir` を取る（記録の更新と重ねない）。
    """
    found = owned_run_dirs(log_dir)
    kept = {p.resolve() for p in [*keep, *_stamped_dir(log_dir)]}
    if limit is not None:
        kept |= {p.resolve() for p in found[max(0, len(found) - limit) :]}
    for path in found:
        if path.resolve() not in kept and not run_protected(path):
            shutil.rmtree(path, ignore_errors=True)
    _prune_stamps(log_dir)


def tree_state(cwd: Path, *, git_of: Callable[[Path], Git] = Git, within: Optional[float] = None) -> Optional[str]:
    """未コミットの変更が無ければ HEAD の木の id。変更があるか git を打てないか、`within` 秒で終わらなければ None。

    `Git.rev_parse` は参照の後ろに `^{commit}` を足すので木に使えない（`HEAD^{tree}^{commit}` は失敗する）。
    """
    try:
        git = git_of(cwd)
        if within is not None:
            git = replace(git, deadline=time.monotonic() + within)
        if git.status_paths():
            return None
        return git.run("rev-parse", "HEAD^{tree}").strip()
    except (GitError, OSError):  # noqa: NDF401 外部コマンド: git を打てなければ同じ内容の合格を調べず、suite を打つ
        return None


def default_branch_env_allow(cwd: Path, *, git_of: Callable[[Path], Git] = Git) -> tuple[str, ...]:
    """子へ渡してよい追加の環境変数の名前: リモートの既定ブランチにコミットされた `.ndf/project.json` の `test.env_allow`。

    作業ブランチ（作業場所）の設定は読まない（承認を経ていない変更で秘密の変数を子へ渡させない）。読めなければ空。
    既定ブランチは取得済みの `refs/remotes/<remote>/HEAD` を git に辿らせ、名前を求める起動と読む起動を 1 回にまとめる
    （`HEAD` が無ければ `show` が失敗して空）。
    """
    try:
        git = git_of(cwd)
        remote = git.remote()
        path = f"{identity.FIXED_WORDS['ndf_settings_dir']}/{declared.PROJECT_FILE}"
        found = json.loads(git.run("show", f"refs/remotes/{remote}/HEAD:{path}"))
    except (GitError, OSError, ValueError):  # 読めなければ既定の一覧の変数だけを渡す
        return ()
    test = found.get("test") if isinstance(found, Mapping) else None
    raw = test.get("env_allow") if isinstance(test, Mapping) else None
    return tuple(n for n in raw if isinstance(n, str) and n) if isinstance(raw, list) else ()


def shown(name: str) -> str:
    """外へ出す suite の名前（ログのファイル名・結果 JSON・`summary`）。認証情報を伏せる。"""
    return redact_output(name)


def env_policy(allow: Sequence[str]) -> str:
    """suite へ渡す環境の決め方（既定の一覧に足す変数の名前）を表す値（キーの一部）。順番と重なりによらず同じ値になる。

    渡す環境が違う回の合格を、確かめていない環境の合格として使わないために比べる。変数の値は入れない。
    """
    return json.dumps(sorted(set(allow)), ensure_ascii=False)


def stamp_of(tree: Optional[str], suites: Sequence[scoped.LintSuite], timeout: float, secret: Optional[bytes], env: str) -> Optional[Key]:
    """記録と比べるキー。`tree` か HMAC のキーが None なら None。"""
    if tree is None or secret is None:
        return None
    return Key(tree, float(timeout), tuple((stamp_digest(secret, s.name), stamp_digest(secret, s.command)) for s in suites), env)


def _stamp_key(stamp: Mapping[str, Any]) -> Optional[Key]:
    tree, timeout, suites, env = stamp.get("tree"), stamp.get("timeout"), stamp.get("suites"), stamp.get("env")
    if not isinstance(tree, str) or isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not isinstance(suites, list):
        return None
    if not isinstance(env, str):
        return None
    pairs = [tuple(s) for s in suites if isinstance(s, list) and len(s) == 2 and all(isinstance(x, str) for x in s)]
    return Key(tree, float(timeout), tuple(pairs), env) if len(pairs) == len(suites) else None  # type: ignore[arg-type]


def stamp_path(log_dir: Path, key: Key) -> Path:
    """キー `key` の合格の記録のファイル（`passed/<キーの sha256>.json`）。"""
    body = json.dumps([key.tree, key.timeout, [list(s) for s in key.suites], key.env], ensure_ascii=False)
    return log_dir / STAMP_DIR / f"{hashlib.sha256(body.encode('utf-8')).hexdigest()}.json"


def _stamp_dir_usable(log_dir: Path) -> bool:
    """合格の記録の保存先 `passed` を使ってよいか（まだ無いか、リンクでないディレクトリ）。リンクなら、先は利用者のものとして読み書きしない。"""
    folder = log_dir / STAMP_DIR
    return not folder.is_symlink() and (folder.is_dir() or not folder.exists())


def _stamp_files(log_dir: Path) -> list[Path]:
    """NDF が書いた合格の記録（`_is_stamp`）のファイル（新しい順）。ほかの JSON は数えない。"""
    if not _stamp_dir_usable(log_dir):
        return []
    files = [p for p in (log_dir / STAMP_DIR).glob("*.json") if p.is_file() and not p.is_symlink() and _is_stamp(p)]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _stamp_run_dir(path: Path) -> Path:
    """`_is_stamp` の記録が指す回のディレクトリ。"""
    stamp = _load_mapping(path)
    return Path(str(stamp["run_dir"])) if stamp is not None else path.parent


def _stamped_dir(log_dir: Path) -> list[Path]:
    """新しい順に `keep_runs()` 個の記録が指す回のディレクトリ。"""
    return [_stamp_run_dir(p) for p in _stamp_files(log_dir)[: keep_runs()]]


def _prune_stamps(log_dir: Path) -> None:
    """保持数を超えた古い記録と、指す回のディレクトリがもう無い記録を消す。NDF の記録でないファイルは消さない。"""
    for index, path in enumerate(_stamp_files(log_dir)):
        if index >= keep_runs() or not _stamp_run_dir(path).is_dir():
            _remove_quietly(path)


def _failed_in(item: Mapping[str, Any]) -> bool:
    """`lint.json` の `items` の 1 件が、落ちたか上限を超えたか。飛ばした件は含まない。"""
    return item.get("timed_out") is True or (item.get("skipped") is not True and item.get("passed") is not True)


def passed_before(log_dir: Path, key: Key, advisory: frozenset[int]) -> Optional[Reused]:
    """記録が同じキーを持ち、今の設定で止める suite が合格の回ですべて通っていれば `Reused`。使えなければ None。

    キーが同じなら suite の並びも同じなので、回の `lint.json` の件は位置（`position`）で突き合わせる。位置は
    `scoped.lint_suites` が返す一覧（テストの suite・形の違う要素・`test.lint_ci_only_suites` の suite を除いた後）の
    1 から数えた番号で、`test.suites` 全体の添字ではない。`advisory` は今の設定で止めない suite の、同じ一覧での位置。
    """
    stamp = _load_mapping(stamp_path(log_dir, key)) if _stamp_dir_usable(log_dir) else None
    if stamp is None or _stamp_key(stamp) != key or not isinstance(stamp.get("run_dir"), str):
        return None
    run_dir = Path(stamp["run_dir"])
    saved = _load_mapping(run_dir / RESULT_COPY)
    items = saved.get("items") if saved is not None else None
    if not isinstance(items, list):
        return None
    by_position = {i.get("position"): i for i in items if isinstance(i, Mapping)}
    positions = range(1, len(key.suites) + 1)
    for position in positions:
        if position in advisory:
            continue
        item = by_position.get(position)
        if item is None or item.get("passed") is not True:
            return None
    failed = tuple(str(by_position[p].get("suite")) for p in positions if p in by_position and _failed_in(by_position[p]))
    return Reused(run_dir, failed)


@dataclass(frozen=True)
class LintBounds:
    """設定から 1 回だけ求める、止めない suite の名前（`advisory`）と suite 1 本の上限（`timeout`）。合格の記録との突き合わせと suite の実行に同じ値を渡す（PR 5191 の指摘 r4-8）。"""

    advisory: frozenset[str]
    timeout: float

    @classmethod
    def of(cls, project: Mapping[str, Any]) -> LintBounds:
        return cls(means.lint_advisory_suites(project), means.lint_suite_limit(project))


def current_key(
    suites: Sequence[scoped.LintSuite], bounds: LintBounds, tree: Optional[str], secret: Optional[bytes], env: str
) -> tuple[Optional[Key], frozenset[int]]:
    """今の設定の `suites`・`bounds` と木 `tree` と環境の決め方 `env` の、合格の記録と比べるキーと、止めない suite の位置（`passed_before` の `advisory`）。"""
    key = stamp_of(tree, suites, bounds.timeout, secret, env)
    return key, frozenset(i for i, s in enumerate(suites, 1) if s.name in bounds.advisory)


def _project_of(read: Optional[tuple[Path, object]]) -> Mapping[str, Any]:
    """`lint_steps.read_lint_settings` が返した設定の中身。設定が無いか中身が辞書でなければ空。"""
    return read[1] if read is not None and isinstance(read[1], Mapping) else {}


def _lint_section(project: Mapping[str, Any]) -> tuple[Mapping[str, Any], list[scoped.LintSuite]]:
    """設定の `test` のセクション（辞書でなければ空）と、そこから取り出した静的解析の suite（`scoped.lint_suites`）。"""
    test = project.get("test") if isinstance(project.get("test"), Mapping) else {}
    return test, scoped.lint_suites(test)


def pass_reusable(log_dir: Path, cwd: Path, *, probe: Probe = tree_state, allow: Optional[Allow] = None) -> bool:
    """`cwd` で `--log-dir log_dir` の `ndf route lint` を打てば、suite を打たずに合格の記録を使うか（決定 8 と同じ突き合わせ）。

    マージを断られた単位を、静的解析を打ち直さずに push から流し直してよいかを決める（PR 5191 の指摘 r3-6）。キーを作らず、
    キーか記録が無い・設定を読めない・suite が無いか名前が重なる・未コミットの変更がある・記録が今の設定と木のキーに合わなければ偽。
    """
    secret = read_secret(log_dir)
    if secret is None:
        return False
    try:
        read = lint_steps.read_lint_settings(cwd)
    except declared.NdfSettingsError:  # noqa: NDF401 ファイル: 読めない設定では突き合わせられないので、静的解析から流し直す
        return False
    project = _project_of(read)
    suites = _lint_section(project)[1]
    if not suites or _names_twice(suites):
        return False
    tree = probe(cwd)
    if tree is None:
        return False
    key, soft = current_key(suites, LintBounds.of(project), tree, secret, env_policy((allow or default_branch_env_allow)(cwd)))
    return key is not None and passed_before(log_dir, key, soft) is not None


def _is_stamp(path: Path) -> bool:
    """`path` が NDF の書いた合格の記録か: 中身が記録の形で、ファイル名が中身のキーから作る名前（`stamp_path`）と一致する。"""
    stamp = _load_mapping(path)
    key = _stamp_key(stamp) if stamp is not None else None
    if stamp is None or key is None or not isinstance(stamp.get("run_dir"), str) or not stamp["run_dir"]:
        return False
    return path.name == stamp_path(path.parent.parent, key).name


def _is_result(path: Path) -> bool:
    """`path` が `ndf route lint` の書いた結果 JSON か（`metrics.lint` で `ndf route` のほかのサブコマンドの結果と見分ける）。"""
    found = _load_mapping(path)
    metrics = found.get("metrics") if found is not None else None
    return (
        found is not None
        and found.get("tool") == TOOL
        and isinstance(found.get("status"), str)
        and isinstance(metrics, Mapping)
        and metrics.get(LINT_METRIC) is True
    )


def as_lint(found: Mapping[str, Any]) -> dict[str, Any]:
    """結果に lint の結果だと分かる項目（`metrics.lint`）を足す。"""
    metrics = found.get("metrics")
    return {**found, "metrics": {**(metrics if isinstance(metrics, Mapping) else {}), LINT_METRIC: True}}


def write_stamp(log_dir: Path, key: Optional[Key], run_dir: Path, *, ok: bool) -> Optional[Pending]:
    """結果が `ok` の回は、キーと回のディレクトリだけをこの回の仮の記録へ書いてそのパスを返す。ほかは None。

    suite ごとの結果は回の `lint.json` が持つ。仮の記録は `passed_before` が読まず、後処理がすべて済んでから
    `promote_stamp` で `passed.json` にする（途中で止まった回を合格として使わない）。既にある `passed.json` が NDF の
    記録でないか書き込めなければ、置き換えないので書かない。書けなければ仮の記録を消して例外を送る。
    """
    target = stamp_path(log_dir, key) if key is not None else None
    if not ok or key is None or target is None or not _stamp_dir_usable(log_dir) or not _replaceable(target, _is_stamp):
        return None
    pending = lint_pending.temp_for(target)
    body = {"tree": key.tree, "timeout": key.timeout, "suites": [list(s) for s in key.suites], "env": key.env, "run_dir": str(run_dir)}
    try:
        pending.path.write_text(json.dumps(body, ensure_ascii=False) + "\n", encoding="utf-8")
    except BaseException:
        lint_pending.drop_pending(pending)
        raise
    return pending


def drop_stamp(log_dir: Path, key: Optional[Key]) -> None:
    """落ちた回の後に、同じキーの前の合格の記録を消す。ほかのキーの記録には触れない。NDF の記録でないか書き込めないファイルは消さない。"""
    if key is None:
        return
    path = stamp_path(log_dir, key)
    with lock_dir(log_dir):
        if _stamp_dir_usable(log_dir) and os.path.lexists(path) and _replaceable(path, _is_stamp):
            _remove_quietly(path)


def promote_stamp(pending: Pending, within: Optional[float] = None) -> None:
    """仮の記録をキーのファイル（`passed/<キーの sha256>.json`）に差し替える。できないか、ロックを `within` 秒で取れなければ仮の記録を消す（記録が無ければ次の回は suite を打つだけ）。"""
    target = pending.target
    try:
        with lock_dir(target.parent.parent, within):
            if not _stamp_dir_usable(target.parent.parent) or not _replaceable(target, _is_stamp):
                raise FileExistsError(17, "NDF の合格の記録でないので置き換えない", str(target))
            os.replace(pending.path, target)
    except OSError:  # 合格の記録が無くても、次の回が suite を打ち直すだけで結果は変わらない
        lint_pending.drop_pending(pending)
        return
    lint_pending.settled(pending)


def _output_text(found: Any, env: Optional[Mapping[str, str]]) -> str:
    """結果か時間切れの標準出力と標準エラー。認証情報と、子へ足した環境変数の値を伏せる。"""
    parts = [
        v.decode("utf-8", "replace") if isinstance(v, bytes) else v if isinstance(v, str) else "" for v in (found.stdout, found.stderr)
    ]
    return redact_output("".join(parts), lint_secret.added_patterns(env))


def _write_log(path: Path, text: str, append: bool) -> None:
    with path.open("a" if append else "w", encoding="utf-8") as f:
        f.write(text)


def run_one(suite: scoped.LintSuite, index: int, box: Session, timeout: float, *, advisory: bool, append: bool = False) -> Ran:
    """suite 1 本を上限つきで打ち、出力をファイルへ書き、通った・落ちた・超えた・飛ばしたのどれかを返す。"""
    log = log_path(box.run_dir, index, shown(suite.name))
    base = Ran(suite.name, suite.command, index, advisory=advisory, log=str(log))
    started = box.clock()
    try:
        done = box.runner(suite.command, box.cwd, timeout, suites=box.declared, env=box.env)
    except subprocess.TimeoutExpired as exc:
        out = _output_text(exc, box.env)
        _write_log(log, f"{out}上限 {timeout:g} 秒を超えた\n", append)
        return replace(base, timed_out=True, limit=timeout, seconds=box.clock() - started)
    seconds = box.clock() - started
    _write_log(log, _output_text(done, box.env), append)
    code = done.returncode
    if code == 0:
        return replace(base, exit_code=0, passed=True, seconds=seconds)
    if code == NOT_FOUND_EXIT:
        reason = f"コマンドが見つからない（終了コード {NOT_FOUND_EXIT}）。コマンドを入れるか、設定（test.suites）のコマンドを直す"
        return replace(base, skipped=True, skipped_by="not_found", reason=reason, seconds=seconds)
    return replace(base, exit_code=code, seconds=seconds)


def _attempt(index: int, suite: scoped.LintSuite, box: Session, timeout: float, deadline: float, **kw: bool) -> Optional[Ran]:
    """期限までの残りに合わせて上限を縮めて 1 回打つ。残りが無ければ None。縮めた上限で時間切れなら `capped`。"""
    remaining = deadline - box.clock()
    if remaining <= 0:
        return None
    limit = min(timeout, remaining)
    ran = run_one(suite, index, box, limit, **kw)
    return replace(ran, capped=True) if ran.timed_out and limit < timeout else ran


def run_lint_suites(
    suites: Sequence[scoped.LintSuite], box: Session, timeout: float, *, deadline: float, advisory: frozenset[str]
) -> list[Ran]:
    """止める suite → 上限を超えた止める suite の打ち直し → 止めない suite の順に打ち、suite ごとの最後の結果を設定の順に返す。

    `deadline`（`box.clock` の時刻）までの残りが無い止める suite は打たず、返さない。打たなかった止めない suite は
    `skipped_by: budget` の件にする。残りが上限より短ければ上限を残りに縮め（`capped`）、その上限を超えた suite は打ち直さない。
    suite の上限で時間切れになり、打ち直す時に残りが無かった suite は `unretried` にする。
    """
    numbered = list(enumerate(suites, 1))
    hard = [(i, s) for i, s in numbered if s.name not in advisory]
    done: dict[int, Ran] = {}
    for i, s in hard:
        got = _attempt(i, s, box, timeout, deadline, advisory=False)
        if got is not None:
            done[i] = got
    for i, s in hard:
        first = done.get(i)
        if first is None or not first.timed_out or first.capped:
            continue
        again = _attempt(i, s, box, timeout, deadline, advisory=False, append=True)
        done[i] = replace(first, unretried=True) if again is None else replace(again, retried=True, first_seconds=first.seconds)
    for i, s in numbered:
        if s.name in advisory:
            done[i] = _attempt(i, s, box, timeout, deadline, advisory=True) or _unrun_advisory(s, i)
    return [done[i] for i, _ in numbered if i in done]


def _unrun_advisory(suite: scoped.LintSuite, position: int) -> Ran:
    """全体の期限までに時間が残っておらず打たなかった止めない suite。"""
    reason = "ステップ全体の期限までに時間が残っていないので打たなかった"
    return Ran(suite.name, suite.command, position, advisory=True, skipped=True, skipped_by="budget", reason=reason)


def _lint_item(r: Ran) -> dict[str, Any]:
    item: dict[str, Any] = {"kind": "lint_run", "suite": shown(r.suite), "position": r.position, "command": redact_output(r.command)}
    if r.skipped:
        item.update(skipped=True, skipped_by=r.skipped_by, reason=r.reason)
    else:
        if r.exit_code is not None:
            item["exit_code"] = r.exit_code
        item["passed"] = r.passed
        if r.timed_out:
            item.update(timed_out=True, limit=r.limit)
            if r.capped:
                item["capped"] = True
    if r.log is not None and (not r.skipped or r.skipped_by != "budget"):
        item["log"] = r.log
    item["seconds"] = round(r.seconds, 3)
    if r.retried:
        item.update(retried=True, first_seconds=round(r.first_seconds, 3))
    if r.advisory:
        item["advisory"] = True
    return item


def _names_where(ran: Sequence[Ran], pick: Callable[[Ran], bool]) -> list[str]:
    return [shown(r.suite) for r in ran if pick(r)]


def _failed_run(r: Ran) -> bool:
    return not r.skipped and not r.timed_out and not r.passed


def _advisory_note(names: Sequence[str]) -> str:
    return f"（止めない suite の落ち・上限超え: {', '.join(names)}）" if names else ""


def verdict(ran: Sequence[Ran], run_dir: Path, timeout: float, seconds: float, *, unrun: Sequence[str]) -> dict[str, Any]:
    """suite ごとの結果から結果 JSON（`ok`・`check_failed`・`check_timeout`・`deps_missing`）を組む。`summary` の先頭に回のディレクトリを書く。"""
    hard = [r for r in ran if not r.advisory]
    failed = _names_where(hard, _failed_run)
    over = [r for r in hard if r.timed_out]
    soft_bad = _names_where([r for r in ran if r.advisory], lambda r: r.timed_out or _failed_run(r))
    metrics: dict[str, Any] = {
        "runs": sum(1 + int(r.retried) for r in ran if r.skipped_by != "budget"),
        "failed_suites": failed,
        "timed_out_suites": [shown(r.suite) for r in over],
        "skipped_suites": _names_where(ran, lambda r: r.skipped),
        "advisory_failed_suites": soft_bad,
        "unrun_suites": [shown(n) for n in unrun],
        "unretried_suites": _names_where(over, lambda r: r.unretried),
        "seconds": round(seconds, 3),
        "reused": False,
    }
    items = [_lint_item(r) for r in ran]
    head = f"{run_dir}: "
    if over or unrun:
        metrics[local_tests.FAILED_TESTS_KEY] = []
        names = ", ".join(shown(n) for n in [*(r.suite for r in over), *unrun])
        if unrun or any(r.capped or r.unretried for r in over):
            why = (
                f"ステップ全体の上限（{steps.RUN_STEP_LIMIT}）に当たった。時間切れ・打ち直せなかった・打たなかった suite: {names}。"
                "検査の数か所要時間を見直す"
            )
        else:
            why = f"suite の上限 {timeout:g} 秒を打ち直しても超えた: {names}。test.lint_suite_seconds で上限を上げられる"
        tail = f"。落ちた suite: {', '.join(failed)}" if failed else ""
        text = head + why + tail
        return result.stopped(TOOL, "check_timeout", text, items=items, metrics=metrics)
    if failed:
        metrics[local_tests.FAILED_TESTS_KEY] = []
        text = f"{head}静的解析が落ちた: {', '.join(failed)}（出力は {run_dir} の下にある）"
        return result.stopped(TOOL, "check_failed", text, items=items, metrics=metrics)
    missing = _names_where(hard, lambda r: r.skipped_by == "not_found")
    if missing:  # 見つからない検査を飛ばして通ったように見せない（PR 5191 のレビュー r1-6）。CI の必須チェックが無いと誰も解析しない
        metrics[local_tests.FAILED_TESTS_KEY] = []
        text = f"{head}静的解析のコマンドが見つからない: {', '.join(missing)}。コマンドを入れるか、設定（test.suites）のコマンドを直す"
        return result.deps_missing(TOOL, text, items=items, metrics=metrics)
    skipped = metrics["skipped_suites"]
    text = f"{head}静的解析の suite {len(ran)} 本を打ち、止める suite はすべて通った"
    text += f"（飛ばした: {', '.join(skipped)}）" if skipped else ""
    return result.result(TOOL, OK, text + _advisory_note(soft_bad), items, metrics)


def reused_result(got: Reused, key: Key) -> dict[str, Any]:
    """合格を使った回の結果 JSON。止めない suite の落ちは走った回と同じ形で載せる。"""
    metrics = {"runs": 0, "reused": True, "seconds": 0, "failed_suites": [], "advisory_failed_suites": list(got.advisory_failed)}
    text = f"{got.run_dir}: 同じ内容（木 {key.tree}）で通った結果を使った{_advisory_note(got.advisory_failed)}"
    return result.result(TOOL, OK, text, [], metrics)


def _with_tracking(runner: Runner, guard: Guard, run_dir: Path) -> Runner:
    """suite の起動を `guard` へ知らせ、上限をスロットの待ちから数え、終わったら `running.json` を消す `Runner`。"""

    def run(command: str, cwd: Path, timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        guard.pgid, guard.spawning = None, True
        try:
            launch = slots.Launch(on_start=guard.track, count_wait=True, interrupted=lambda: guard.pending is not None)
            return runner(command, cwd, timeout, launch=launch, **kwargs)
        finally:
            guard.pgid, guard.spawning = None, False
            running_file(run_dir).unlink(missing_ok=True)
            if guard.pending is not None:
                raise SystemExit(128 + guard.pending)  # 起動の前（スロットの待ち）に受けた SIGTERM。待ちは中断で抜ける

    return run


def _save_result(path: str, found: Mapping[str, Any]) -> None:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(found, ensure_ascii=False) + "\n", encoding="utf-8")


def _names_twice(suites: Sequence[scoped.LintSuite]) -> list[str]:
    """2 つ以上の suite に付いた名前（設定の順）。止めない suite の指定と合格の記録の読み出しは名前で引くので、重なれば区別できない。"""
    seen: set[str] = set()
    twice: list[str] = []
    for s in suites:
        if s.name in seen and s.name not in twice:
            twice.append(s.name)
        seen.add(s.name)
    return twice


def _publish(
    a: argparse.Namespace, found: Mapping[str, Any], causes_log: Path, stamp: Optional[Callable[[], Optional[Pending]]] = None
) -> None:
    """結果を確定して公開する。合格の結果と合格の記録は、必須の後処理がすべて済んでから見えるようにする。

    1. 合格の記録と結果を、それぞれの差し替え先の下の NDF 専用の保存先に作ったこの回の仮のファイルへ書く（`lint_pending`）
    2. `ok` なら同じ原因の記録を消す（消す前の中身をバックアップする）
    3. 仮のファイルを `--result` へ差し替える（ここで初めて結果が見える）。`--result` が NDF の結果でなければ置き換えない
    4. 仮の合格の記録を `passed.json` へ差し替える

    1〜3 のどこかで失敗したら、バックアップした同じ原因の記録を戻し、この回に作った仮のファイルだけを消して例外を送る
    （呼び手が止まった結果を書く）。既にある `passed.json` と `--result` には触れない。
    1〜3 の途中で外から止められても、この回の結果は `--result` に見えず（起動の時に消してある）、この回の合格の記録も使われない。
    そのとき残った仮のファイルは、次の回の始めに `lint_pending.reclaim_stale` が保存先から消す。
    """
    out = Path(a.result)
    staged: Optional[Pending] = None
    pending: Optional[Pending] = None
    kept: Optional[bytes] = None
    try:
        pending = stamp() if stamp is not None else None
        out.parent.mkdir(parents=True, exist_ok=True)
        staged = lint_pending.temp_for(out)
        _save_result(str(staged.path), found)
        if found.get("status") == "ok":
            kept = _read_quietly(causes_log)  # 判定・検証・失敗したときの復元に、この 1 回の読み込みを使う
            clear_causes(causes_log, kept)
        if not _replaceable(out, _is_result):
            raise FileExistsError(17, "NDF の結果でないか書き込めないので置き換えない", str(out))
        os.replace(staged.path, out)
    except BaseException:
        if kept is not None and not causes_log.exists():
            _write_quietly(causes_log, kept)
        for made in (staged, pending):
            if made is not None:
                lint_pending.drop_pending(made)
        raise
    lint_pending.settled(staged)
    if pending is not None:
        promote_stamp(pending)


def _read_quietly(path: Path) -> Optional[bytes]:
    try:
        return path.read_bytes()
    except OSError:  # noqa: NDF401 ファイル: 無いか読めなければ、戻すものは無い
        return None


def _write_quietly(path: Path, data: bytes) -> None:
    try:
        path.write_bytes(data)
    except OSError:  # noqa: S110 ファイル: 戻せなくても、呼び手は止まった結果を出す
        pass


def _emit_lint(a: argparse.Namespace, found: Mapping[str, Any], causes_log: Path) -> int:
    marked = as_lint(found)
    _publish(a, marked, causes_log)
    return result.emit(marked)


@dataclass(frozen=True)
class Tracked:
    """`run_tracked` の結果: 回の実行ディレクトリと suite の結果。前の回の組を止められなければ `blocked` に理由があり、起動していない。"""

    run_dir: Optional[Path]
    ran: list[Ran]
    blocked: Optional[str] = None


@dataclass(frozen=True)
class Hands:
    """`run_tracked` が使う道具: suite の記述（重さの判定に渡す）・起動と時計の関数・子へ渡す環境（`slots.allowed_env` で絞った値）。"""

    declared: Sequence[Mapping[str, object]]
    runner: Runner
    clock: Callable[[], float]
    env: Mapping[str, str]


@dataclass(frozen=True)
class Claim:
    """`_claim_run` の結果。作業場所を登録できなければ `run_dir` は None で、`blocked` に理由がある。"""

    run_dir: Optional[Path]
    owner: Mapping[str, Any]
    blocked: Optional[str] = None


def _lock_and_register(
    log_dir: Path, cwd: Path, owner: Mapping[str, Any], left: Callable[[], float], *, prune: bool, probe: GroupProbe
) -> tuple[Optional[Path], list[Leftover], Optional[str]]:
    """排他の中で同じ作業場所の回を確かめ、回の実行ディレクトリを登録する。登録した先・止めてよい組・起動してはいけない理由を返す。"""
    run_dir: Optional[Path] = None
    leftover: list[Leftover] = []
    try:
        with lock_dir(log_dir, left()):
            blocked, leftover = find_leftover(log_dir, cwd=cwd, probe=probe)
            if blocked is None:
                run_dir = next_run_dir(log_dir, owner)
                (run_dir / ACTIVE_FILE).touch()
            if run_dir is not None and prune:
                prune_runs(log_dir, [run_dir], limit=keep_runs())
    except Timeout:
        blocked = f"期限までに {log_dir / LOCK_FILE} のロックを取れなかったので、静的解析を起動しなかった"
    return run_dir, leftover, blocked


@contextmanager
def _claim_run(
    log_dir: Path,
    cwd: Path,
    left: Callable[[], float],
    *,
    runs_suites: bool = False,
    stop: Optional[Callable[[int], Optional[bool]]] = None,
    probe: GroupProbe = GroupProbe(),
) -> Iterator[Claim]:
    """作業場所 `cwd` をこの回のものとして登録し、残った組を止める。囲んだ間だけ登録を残す。

    同じ作業場所の回の確かめと登録は 1 つの排他の中で行い、組の停止は登録の後・排他の外で行う。残った組を止めるのは登録できた
    1 つの起動だけになり、停止の待ちは別の作業場所を塞がない。ロックの取得と停止には残り時間 `left()` を渡す。

    `runs_suites` は、登録の後に suite を打つか。打つ回は登録のときに古い回を間引く。打たない回（残った組を止められなかった回も
    含む）のディレクトリは、終わりに消す。消した後の番号は別の起動が使い直せるので、登録を外してからディレクトリを消し、
    その後は同じパスに触れない。
    """
    owner = parent_owner(cwd)
    run_dir, leftover, blocked = _lock_and_register(log_dir, cwd, owner, left, prune=runs_suites, probe=probe)
    if run_dir is None:
        yield Claim(None, owner, blocked)
        return
    discard = True
    try:
        blocked = stop_groups(leftover, left=left, stop=stop, probe=probe)
        discard = blocked is not None or not runs_suites
        yield Claim(run_dir if blocked is None else None, owner, blocked)
    finally:
        _remove_quietly(run_dir / ACTIVE_FILE)
        if discard:
            shutil.rmtree(run_dir, ignore_errors=True)


def stop_leftover(
    log_dir: Path,
    *,
    cwd: Path,
    left: Callable[[], float] = lambda: math.inf,
    stop: Optional[Callable[[int], Optional[bool]]] = None,
    probe: GroupProbe = GroupProbe(),
) -> Optional[str]:
    """suite を打たずに、同じ作業場所の前の回が残した組だけを止める。起動してはいけなければ理由を返す（ほかは None）。

    残りが無ければ（ほとんどの回）、何も登録せず排他も取らない。残りがあれば `run_tracked` と同じ登録（`_claim_run`）をしてから止めるので、
    並んだ起動が同じ組を二重に止めない。登録に使った空の回のディレクトリは消す。
    """
    blocked, found = find_leftover(log_dir, cwd=cwd, probe=probe)
    if blocked is not None or not found:
        return blocked
    with _claim_run(log_dir, cwd, left, stop=stop, probe=probe) as claim:
        return claim.blocked


def run_tracked(
    log_dir: Path,
    cwd: Path,
    suites: Sequence[scoped.LintSuite],
    hands: Hands,
    bounds: LintBounds,
    deadline: float,
) -> Tracked:
    """同じ作業場所の前の回から残った suite を止め、実行ディレクトリを割り当て、追跡つきの runner で suite を打つ。

    `_lint`（`ndf route lint`）と、cross-review のラウンドの静的解析（`round_lint`）が同じ手順を通る。登録（`_claim_run`）は suite がすべて
    終わるまで残す。期限までに止めたと確かめられない前の回の suite か、同じ作業場所で動いている回があるか、期限までに排他を
    取れなければ、起動せずに `blocked` を返す。
    """

    def left() -> float:
        return deadline - hands.clock()

    with _claim_run(log_dir, cwd, left, runs_suites=True) as claim:
        run_dir = claim.run_dir
        if run_dir is None:
            return Tracked(None, [], claim.blocked)
        with stop_on_sigterm(run_dir, owner=claim.owner) as guard:
            box = Session(cwd, run_dir, hands.declared, _with_tracking(hands.runner, guard, run_dir), hands.clock, hands.env)
            ran = run_lint_suites(suites, box, bounds.timeout, deadline=deadline, advisory=bounds.advisory)
    return Tracked(run_dir, ran)


@dataclass(frozen=True)
class Tools:
    """`_lint` が使う起動・時計・木の照会の関数と、期限を数え始めた時刻（`clock` の時刻）。"""

    runner: Runner
    clock: Callable[[], float]
    probe: Probe
    start: float
    allow: Optional[Allow] = None


def _lint(a: argparse.Namespace, cwd: Path, project: Mapping[str, Any], tools: Tools) -> int:
    runner, clock, start = tools.runner, tools.clock, tools.start
    test, suites = _lint_section(project)
    causes_log = Path(a.causes_log)
    log_dir = Path(a.log_dir)
    deadline = start + step_budget()
    # 検査の対象が無くなっていても、前の回から残った suite を止める
    unsure = stop_leftover(log_dir, cwd=cwd, left=lambda: deadline - clock())
    if unsure is not None:
        return _emit_lint(a, result.stopped(TOOL, "precondition", unsure), causes_log)
    twice = _names_twice(suites)
    if twice:
        return _emit_lint(
            a, result.stopped(TOOL, "invalid", f"静的解析の suite の名前が重なっている: {', '.join(shown(n) for n in twice)}"), causes_log
        )
    if not suites:
        return _emit_lint(a, result.result(TOOL, OK, "静的解析の suite が無い", metrics={"runs": 0}), causes_log)
    bounds = LintBounds.of(project)
    advisory, timeout = bounds.advisory, bounds.timeout
    tree = tools.probe(cwd)
    allowed = tuple((tools.allow or default_branch_env_allow)(cwd))
    key, soft = current_key(suites, bounds, tree, stamp_secret(log_dir) if tree is not None else None, env_policy(allowed))
    reused = passed_before(log_dir, key, soft) if key is not None else None
    if key is not None and reused is not None:
        with lock_dir(log_dir):
            prune_runs(log_dir, [reused.run_dir], limit=None)
        return _emit_lint(a, reused_result(reused, key), causes_log)
    raw = test.get("suites")
    declared_suites = [s for s in raw if isinstance(s, Mapping)] if isinstance(raw, list) else []
    env = slots.allowed_env(os.environ, allow=allowed)
    tracked = run_tracked(log_dir, cwd, suites, Hands(declared_suites, runner, clock, env), bounds, deadline)
    if tracked.run_dir is None:
        return _emit_lint(a, result.stopped(TOOL, "precondition", tracked.blocked or "前の回の静的解析を止められない"), causes_log)
    run_dir, ran = tracked.run_dir, tracked.ran
    seen = {r.suite for r in ran}
    unrun = [s.name for s in suites if s.name not in advisory and s.name not in seen]
    found = as_lint(verdict(ran, run_dir, timeout, clock() - start, unrun=unrun))
    ok = found["status"] == "ok"
    (run_dir / RESULT_COPY).write_text(json.dumps(found, ensure_ascii=False) + "\n", encoding="utf-8")
    _publish(a, found, causes_log, lambda: write_stamp(log_dir, key, run_dir, ok=ok))
    if ok:
        with lock_dir(log_dir):
            prune_runs(log_dir, [run_dir], limit=None)  # 前の回の消去は、合格の後処理がすべて済んでから
    else:
        drop_stamp(log_dir, key)  # 同じキーの前の合格の記録は、この回の結果が見えてから消す
    return result.emit(found)


def cmd_lint(
    a: argparse.Namespace,
    *,
    runner: Runner = slots.run_command,
    clock: Callable[[], float] = time.monotonic,
    probe: Probe = tree_state,
    allow: Optional[Allow] = None,
) -> int:
    """期限は起動した時から数える（設定と Git の照会・残った組の停止・ログの掃除の時間も含める）。

    suite へ渡す環境は `slots.allowed_env` で絞る。追加の変数は `allow`（省けば `default_branch_env_allow`）が許す。

    始めに前の回の `--result` を消し、途中で止まっても前の回の結果を今回の結果として読ませない。消すのは NDF の結果で
    書き込めるファイルだけで、利用者のファイルか読み取り専用のファイルなら、消さず書かずに止まった結果を標準出力へ出す。
    """
    start = clock()
    cwd = Path.cwd()
    out = Path(a.result)
    if not _replaceable(out, _is_result):
        why = f"--result の {out} は ndf route lint の結果でないか書き込めないので、消さず上書きしない。別のパスを渡して打ち直す"
        return result.emit(as_lint(result.stopped(TOOL, "precondition", why)))
    lint_pending.reclaim_stale(out)  # 公開の途中で止まった前の回の仮の結果
    if _stamp_dir_usable(Path(a.log_dir)):
        lint_pending.reclaim_stale(Path(a.log_dir) / STAMP_DIR / "_")  # 同じく、仮の合格の記録
    lint_pending.reclaim_stale(Path(a.log_dir) / lint_secret.HMAC_KEY_FILE)  # 書きかけの HMAC のキー
    try:
        out.unlink(missing_ok=True)
        read = lint_steps.read_lint_settings(cwd)  # 組む側（`lint_steps.declares_lint`）と同じ範囲で探す（PR 5191 の指摘 r2-3）
    except declared.NdfSettingsError as exc:
        return _emit_stopped(a, result.stopped(TOOL, "invalid", f"設定 {exc.path} を読めない: {exc.cause}"))
    except OSError as exc:
        return _emit_stopped(a, _os_failure(exc))
    project = _project_of(read)
    try:
        return _lint(a, cwd, project, Tools(runner, clock, probe, start, allow))
    except slots.Stopped as exc:
        return _emit_stopped(a, result.stopped(TOOL, exc.cause, exc.summary(), items=exc.retired))
    except OSError as exc:
        return _emit_stopped(a, _os_failure(exc))


def _os_failure(exc: OSError) -> dict[str, Any]:
    where = f"{exc.filename}: " if exc.filename else ""
    return result.stopped(TOOL, "precondition", f"{where}{exc.strerror or exc}")


def _emit_stopped(a: argparse.Namespace, found: Mapping[str, Any]) -> int:
    """止まった結果を `--result` へ書いて出す。書けなければ `--result` を消し（前の結果を読ませない）、標準出力へは出す。

    `--result` が NDF の結果でないか書き込めなければ、書かず消さずに標準出力へだけ出す。
    """
    marked = as_lint(found)
    if not _replaceable(Path(a.result), _is_result):
        return result.emit(marked)
    try:
        _save_result(a.result, marked)
    except OSError:
        _remove_quietly(Path(a.result))
    return result.emit(marked)
