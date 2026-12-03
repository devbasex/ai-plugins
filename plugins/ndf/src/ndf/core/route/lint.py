"""`ndf route lint` の本体: 設定の静的解析の suite（`kind: lint`）を push の前に手元で打ち、合否を結果 JSON にする（#5007）。

    ndf route lint --result <結果 JSON のファイル> --log-dir <回のディレクトリの保存先> --causes-log <同じ原因の記録>

- 打つ順は 3 つ: 止める suite を設定の順に 1 回ずつ → 上限を超えた止める suite だけを 1 回打ち直す → 止めない suite
  （`test.lint_advisory_suites`）を 1 回ずつ。終了コード 127 の suite は飛ばし（判定は CI に任せる）、止めない suite の落ちは `ok`。
- suite 1 本の上限は `test.lint_suite_seconds`（無ければ `route.lint`）。ステップ全体の上限（`supervise.run-step`）から
  取り置きを引いた期限までの残りに合わせて縮める。
- 打つたびに `--log-dir` の下の番号つきのディレクトリへ suite ごとの出力と結果の写し（`lint.json`）を残す。落ちている間は
  新しいものから `keep_runs()` 個、`ok` の回にはその回のほかを消す。消すのは NDF が作った回のディレクトリ（`RUN_MARK` のあるもの）だけ。
- `ok` の回は合格の記録（`passed.json`: 木の id・上限・suite の並びと回のディレクトリ）を残す。作業場所に未コミットの変更が無く、
  キーが同じなら、suite を打たずに合格の回の結果を使う（決定 8）。
- SIGTERM を受けたら、動いている suite のプロセスの組へ猶予なしで SIGKILL を送ってから終わる。残った組は次の回の最初に、
  ホスト・OS の起動時刻・PID の名前空間・組の先頭の起動時刻で前の回の組と確かめたときだけ止める。確かめられなければ止まる。
- suite の出力・コマンド・名前は、ログ・結果 JSON・状態のファイルへ書く前に認証情報を伏せる。合格の記録は名前とコマンドの
  HMAC を持つ。HMAC のキーは `--log-dir` の、この利用者だけが読み書きできるファイル（`HMAC_KEY_FILE`）にだけ置く（キーの無いハッシュは総当たりで戻せる）。
- suite へ渡す環境は `slots.allowed_env` で絞る。追加の変数はリモートの既定ブランチの `test.env_allow` だけが許す。
- `--result` と `passed.json` は、NDF の書いたファイルで書き込めるときだけ消すか置き換える。`--result` は lint の結果
  （`metrics.lint`）に限る。`--causes-log` と `running.json` も、NDF の記録と確かめられたものだけを消す。

結果 JSON を標準出力へ 1 行で出す。
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from stat import S_ISREG
from typing import Any, Optional

import psutil

from ndf import cli, identity, process_group
from ndf.adapters.git import Git, GitError
from ndf.adapters.run_log import redact_output
from ndf.contracts import limits, result
from ndf.contracts.exit_codes import OK
from ndf.core.plan import steps
from ndf.core.route import lint_pending, local_tests
from ndf.core.route.lint_pending import Pending
from ndf.core.route.lint_pending import load_mapping as _load_mapping
from ndf.core.route.lint_pending import remove_quietly as _remove_quietly
from ndf.testing import declared, means, scoped, slots

TOOL = cli.tool_of(__package__)
# 打ち切った suite の組を止める猶予の上限の設定の名前
STOP_POLICY = slots.STOP_TEST
# コマンドが見つからない終了コード（シェル）
NOT_FOUND_EXIT = 127
STAMP_FILE = "passed.json"
RUNNING_FILE = "running.json"
RESULT_COPY = "lint.json"
# NDF が作った回のディレクトリに置くファイル（`prune_runs` はこのファイルのあるディレクトリだけを消す）
RUN_MARK = ".ndf-lint-run"
# 合格の記録の識別子（HMAC）のキーのファイルと、キーのバイト数
HMAC_KEY_FILE = ".ndf-lint-key"
HMAC_KEY_BYTES = 32
# lint の結果に付ける `metrics` の項目（`--result` を消す・置き換える前に、ほかのサブコマンドの結果と見分ける）
LINT_METRIC = "lint"

Runner = Callable[..., subprocess.CompletedProcess[str]]
Probe = Callable[[Path], Optional[str]]
# 子へ渡してよい追加の環境変数の名前を、作業ブランチの外の承認済みの設定から読む関数
Allow = Callable[[Path], Sequence[str]]
# 組の先頭のプロセスを確かめる値（ホスト・OS の起動時刻・PID の名前空間・先頭の起動時刻）。確かめられなければ None
Identify = Callable[[int], Optional[dict[str, str]]]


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

    `env` は `slots.allowed_env` で絞った環境（None なら `run_command` が親の環境をすべて渡すので、`_lint` は必ず絞って渡す）。
    """

    cwd: Path
    run_dir: Path
    declared: Sequence[Mapping[str, object]]
    runner: Runner
    clock: Callable[[], float] = time.monotonic
    env: Optional[Mapping[str, str]] = None


@dataclass(frozen=True)
class Key:
    """記録と比べるキー: 木の id・上限の秒・設定の順の suite の名前とコマンドの HMAC の組の並び。"""

    tree: str
    timeout: float
    suites: tuple[tuple[str, str], ...]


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


def _run_dirs(log_dir: Path) -> list[tuple[int, Path]]:
    """`log_dir` の下の番号つきのディレクトリ（番号の小さい順）。"""
    if not log_dir.is_dir():
        return []
    return sorted((int(p.name), p) for p in log_dir.iterdir() if p.is_dir() and p.name.isdigit())


def next_run_dir(log_dir: Path) -> Path:
    """既にある番号の最大に 1 を足した 3 桁の番号のディレクトリを作り、NDF が作ったことを示すファイル（`RUN_MARK`）を置いて返す。"""
    found = _run_dirs(log_dir)
    run_dir = log_dir / f"{(found[-1][0] if found else 0) + 1:03d}"
    run_dir.mkdir(parents=True)
    (run_dir / RUN_MARK).touch(exist_ok=False)
    return run_dir


def _owned_run_dir(path: Path) -> bool:
    """NDF が作った回のディレクトリか（リンクでないディレクトリで、`RUN_MARK` が通常のファイルとしてある）。"""
    mark = path / RUN_MARK
    return not path.is_symlink() and path.is_dir() and mark.is_file() and not mark.is_symlink()


def prune_runs(log_dir: Path, keep: Sequence[Path], *, limit: Optional[int]) -> None:
    """NDF が作った回のディレクトリを消す。`limit` が None なら `keep` 以外すべて、数なら新しい順にその数と `keep` を残す。

    `RUN_MARK` の無い番号の名前のディレクトリは、利用者のものとして数えず消さない。消せなければ残す。
    """
    found = [(n, p) for n, p in _run_dirs(log_dir) if _owned_run_dir(p)]
    kept = {p.resolve() for p in keep}
    if limit is not None:
        kept |= {p.resolve() for _, p in found[max(0, len(found) - limit) :]}
    for _, path in found:
        if path.resolve() not in kept:
            shutil.rmtree(path, ignore_errors=True)


def _is_causes(data: bytes) -> bool:
    """`data` が NDF の書いた同じ原因の記録（空でなく、どの行も `{"key": 文字列}` の JSON）の中身か。"""
    try:
        rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    except ValueError:  # noqa: NDF401 ファイル: UTF-8 でないか JSON でない行のある記録は、NDF の記録と確かめられない
        return False
    return bool(rows) and all(isinstance(r, Mapping) and isinstance(r.get("key"), str) for r in rows)


def _blank(data: bytes) -> bool:
    """`data` が空か空白だけか（`route repeat` は記録なしとして読む）。UTF-8 でなければ空白だけと確かめられない。"""
    try:
        return not data.decode("utf-8").strip()
    except ValueError:  # noqa: NDF401 ファイル: UTF-8 でない記録は空白だけと確かめられない
        return False


def clear_causes(path: Path, data: Optional[bytes]) -> None:
    """同じ原因の記録を消す。`data` は呼び手が読んだ記録の中身（読めなければ None）で、判定と検証にはこれを使い読み直さない。

    無いか、リンクでない通常のファイルで空か空白だけ（記録なし）なら何もしない（空のファイルは利用者が用意したものかもしれないので残す）。
    NDF の記録と確かめられないか書き込めなければ、消さずに例外を送る（呼び手は `ok` と言わない）。
    """
    if not os.path.lexists(path):
        return
    regular = path.is_file() and not path.is_symlink()
    if regular and data is not None and _blank(data):
        return
    if data is None or not _replaceable(path, lambda _p: _is_causes(data)):
        raise FileExistsError(17, "NDF の同じ原因の記録と確かめられないので消さない。中身を確かめて消すか移してから打ち直す", str(path))
    path.unlink()


def tree_state(cwd: Path, *, git_of: Callable[[Path], Git] = Git) -> Optional[str]:
    """未コミットの変更が無ければ HEAD の木の id。変更があるか git を打てなければ None。

    `Git.rev_parse` は参照の後ろに `^{commit}` を足すので木に使えない（`HEAD^{tree}^{commit}` は失敗する）。
    """
    try:
        git = git_of(cwd)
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


def stamp_digest(secret: bytes, value: str) -> str:
    """記録へ書く suite の名前・コマンドの代わりの HMAC-SHA256。

    名前とコマンドは認証情報を含みうる。キーの無いハッシュは短い秘密なら総当たりで戻せるので、外へ出ないキー（`stamp_secret`）で作る。
    """
    return hmac.new(secret, value.encode("utf-8"), "sha256").hexdigest()


def _read_secret(path: Path) -> Optional[bytes]:
    """HMAC のキーのファイルの中身。リンクでない通常のファイルで、この回の利用者が持ち、グループとほかの利用者の権限が無く、
    `HMAC_KEY_BYTES` バイトのときだけ返す。ほかは None。"""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:  # noqa: NDF401 ファイル: 開けないキーは使わない（合格の記録を使わず suite を打つ）
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        data = f.read(HMAC_KEY_BYTES + 1)
    private = S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and st.st_mode & 0o077 == 0
    return data if private and len(data) == HMAC_KEY_BYTES else None


def stamp_secret(log_dir: Path) -> Optional[bytes]:
    """合格の記録の識別子の HMAC のキー。`log_dir` の `HMAC_KEY_FILE` を読み、無ければこの利用者だけが読み書きできる形で作る。

    使えるキーと確かめられなければ（ほかの利用者も読める・リンク・長さが違う）None で、合格の記録を読みも書きもしない。

    作るときは、NDF 専用の保存先の仮のファイル（`lint_pending.temp_for`、権限 0600）へ書き終えてから、最終名へハードリンクで
    公開する。最終名に書きかけのキーは現れないので、途中で止まっても次の回は作り直せる。リンクは最終名が既にあれば失敗するので、
    並んで動く回が先に公開したキーは置き換えず、それを読む。仮のファイルはこの回が消し、止まって残ったものは次の回の始めに
    `lint_pending.reclaim_stale`（合格の記録と同じ保存先）が消す。
    """
    path = log_dir / HMAC_KEY_FILE
    log_dir.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(path):  # 既にあるキー（前の回か、並んで動く回が作った）を確かめて使う
        return _read_secret(path)
    try:
        pending = lint_pending.temp_for(path)
    except OSError:  # noqa: NDF401 ファイル: 保存先を用意できなければ、合格の記録を使わず suite を打つ
        return None
    try:
        pending.path.write_bytes(secrets.token_bytes(HMAC_KEY_BYTES))
        os.link(pending.path, path)
    except FileExistsError:  # 並んで動く回が先に公開した。そのキーを使う
        pass
    except OSError:  # noqa: NDF401 ファイル: キーを公開できなければ、合格の記録を使わず suite を打つ
        return None
    finally:
        lint_pending.drop_pending(pending)
    return _read_secret(path)


def shown(name: str) -> str:
    """外へ出す suite の名前（ログのファイル名・結果 JSON・`summary`）。認証情報を伏せる。"""
    return redact_output(name)


def stamp_of(tree: Optional[str], suites: Sequence[scoped.LintSuite], timeout: float, secret: Optional[bytes]) -> Optional[Key]:
    """記録と比べるキー。`tree` か HMAC のキーが None なら None。"""
    if tree is None or secret is None:
        return None
    return Key(tree, float(timeout), tuple((stamp_digest(secret, s.name), stamp_digest(secret, s.command)) for s in suites))


def _stamp_key(stamp: Mapping[str, Any]) -> Optional[Key]:
    tree, timeout, suites = stamp.get("tree"), stamp.get("timeout"), stamp.get("suites")
    if not isinstance(tree, str) or isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not isinstance(suites, list):
        return None
    pairs = [tuple(s) for s in suites if isinstance(s, list) and len(s) == 2 and all(isinstance(x, str) for x in s)]
    return Key(tree, float(timeout), tuple(pairs)) if len(pairs) == len(suites) else None  # type: ignore[arg-type]


def _stamped_dir(log_dir: Path) -> list[Path]:
    """記録が指す回のディレクトリ（無ければ空）。"""
    stamp = _load_mapping(log_dir / STAMP_FILE)
    run_dir = stamp.get("run_dir") if stamp is not None else None
    return [Path(run_dir)] if isinstance(run_dir, str) and run_dir else []


def _failed_in(item: Mapping[str, Any]) -> bool:
    """`lint.json` の `items` の 1 件が、落ちたか上限を超えたか。飛ばした件は含まない。"""
    return item.get("timed_out") is True or (item.get("skipped") is not True and item.get("passed") is not True)


def passed_before(log_dir: Path, key: Key, advisory: frozenset[int]) -> Optional[Reused]:
    """記録が同じキーを持ち、今の設定で止める suite が合格の回ですべて通ったか `not_found` で飛ばされていれば `Reused`。使えなければ None。

    キーが同じなら suite の並びも同じなので、回の `lint.json` の件は位置（`position`）で突き合わせる。位置は
    `scoped.lint_suites` が返す一覧（テストの suite・形の違う要素・`test.lint_ci_only_suites` の suite を除いた後）の
    1 から数えた番号で、`test.suites` 全体の添字ではない。`advisory` は今の設定で止めない suite の、同じ一覧での位置。
    """
    stamp = _load_mapping(log_dir / STAMP_FILE)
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
        if item is None or not (item.get("passed") is True or item.get("skipped_by") == "not_found"):
            return None
    failed = tuple(str(by_position[p].get("suite")) for p in positions if p in by_position and _failed_in(by_position[p]))
    return Reused(run_dir, failed)


def _is_stamp(path: Path) -> bool:
    """`path` が NDF の書いた合格の記録の形か。"""
    stamp = _load_mapping(path)
    return stamp is not None and _stamp_key(stamp) is not None and isinstance(stamp.get("run_dir"), str)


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


def _replaceable(path: Path, ours: Callable[[Path], bool]) -> bool:
    """`path` を消すか置き換えてよいか: 無いか、リンクでない通常のファイルで、書き込めて、NDF の書いた用途のファイル（`ours`）。

    置き換え（`os.replace`）と削除はファイルの書き込みの制限を見ないので、利用者のファイルと読み取り専用のファイルは残す。
    """
    if not os.path.lexists(path):
        return True
    return path.is_file() and not path.is_symlink() and os.access(path, os.W_OK) and ours(path)


def write_stamp(log_dir: Path, key: Optional[Key], run_dir: Path, *, ok: bool) -> Optional[Pending]:
    """結果が `ok` の回は、キーと回のディレクトリだけをこの回の仮の記録へ書いてそのパスを返す。ほかは None。

    suite ごとの結果は回の `lint.json` が持つ。仮の記録は `passed_before` が読まず、後処理がすべて済んでから
    `promote_stamp` で `passed.json` にする（途中で止まった回を合格として使わない）。既にある `passed.json` が NDF の
    記録でないか書き込めなければ、置き換えないので書かない。書けなければ仮の記録を消して例外を送る。
    """
    if not ok or key is None or not _replaceable(log_dir / STAMP_FILE, _is_stamp):
        return None
    pending = lint_pending.temp_for(log_dir / STAMP_FILE)
    body = {"tree": key.tree, "timeout": key.timeout, "suites": [list(s) for s in key.suites], "run_dir": str(run_dir)}
    try:
        pending.path.write_text(json.dumps(body, ensure_ascii=False) + "\n", encoding="utf-8")
    except BaseException:
        lint_pending.drop_pending(pending)
        raise
    return pending


def drop_stamp(log_dir: Path) -> None:
    """落ちた回の後に、前の合格の記録を消す。NDF の記録でないか書き込めないファイルは消さない。"""
    path = log_dir / STAMP_FILE
    if os.path.lexists(path) and _replaceable(path, _is_stamp):
        _remove_quietly(path)


def promote_stamp(pending: Pending) -> None:
    """仮の記録を `passed.json` に差し替える。できなければ仮の記録を消す（記録が無ければ次の回は suite を打つだけ）。"""
    target = pending.target
    try:
        if not _replaceable(target, _is_stamp):
            raise FileExistsError(17, "NDF の合格の記録でないので置き換えない", str(target))
        os.replace(pending.path, target)
    except OSError:  # 合格の記録が無くても、次の回が suite を打ち直すだけで結果は変わらない
        lint_pending.drop_pending(pending)
        return
    lint_pending.settled(pending)


def _decoded(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value if isinstance(value, str) else ""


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
        out = redact_output(_decoded(exc.stdout) + _decoded(exc.stderr))
        _write_log(log, f"{out}上限 {timeout:g} 秒を超えた\n", append)
        return replace(base, timed_out=True, limit=timeout, seconds=box.clock() - started)
    seconds = box.clock() - started
    _write_log(log, redact_output(_decoded(done.stdout) + _decoded(done.stderr)), append)
    code = done.returncode
    if code == 0:
        return replace(base, exit_code=0, passed=True, seconds=seconds)
    if code == NOT_FOUND_EXIT:
        reason = f"コマンドが見つからない（終了コード {NOT_FOUND_EXIT}）。判定は CI に任せる"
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
    """suite ごとの結果から結果 JSON（`ok`・`check_failed`・`check_timeout`）を組む。`summary` の先頭に回のディレクトリを書く。"""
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
    skipped = metrics["skipped_suites"]
    text = f"{head}静的解析の suite {len(ran)} 本を打ち、止める suite はすべて通った"
    text += f"（飛ばした: {', '.join(skipped)}）" if skipped else ""
    return result.result(TOOL, OK, text + _advisory_note(soft_bad), items, metrics)


def reused_result(got: Reused, key: Key) -> dict[str, Any]:
    """合格を使った回の結果 JSON。止めない suite の落ちは走った回と同じ形で載せる。"""
    metrics = {"runs": 0, "reused": True, "seconds": 0, "failed_suites": [], "advisory_failed_suites": list(got.advisory_failed)}
    text = f"{got.run_dir}: 同じ内容（木 {key.tree}）で通った結果を使った{_advisory_note(got.advisory_failed)}"
    return result.result(TOOL, OK, text, [], metrics)


def _running_file(log_dir: Path) -> Path:
    return log_dir / RUNNING_FILE


# 識別値の種類。`ticks` は時計の補正で変わらない値（Linux の boot_id と `/proc/<pid>/stat` の起動からの clock tick）で、
# 違えば別のものと決められる。`wall` は時計の補正で変わりうる値（psutil の boot_time と create_time。macOS など）で、
# 同じなら同じものと見るが、違っても別のものとは決めない
EXACT, WALL = "ticks", "wall"
_PROC = Path("/proc")
# 先頭の起動時刻を照会できなかった（アクセス拒否など）。プロセスが無い（None）とは分ける
UNREADABLE = "start-not-readable"


def _linux() -> bool:
    """`/proc` で自分を見られる OS（Linux）か。`machine_identity` と `leader_start` が同じ見分け方を使う。"""
    return (_PROC / "self").exists()


def _proc_line(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: 読めなければ、その値で確かめない
        return None


def _linux_start(pid: int) -> Optional[str]:
    """`/proc/<pid>/stat` の 22 番目の欄（起動からの clock tick）。プロセスが無ければ None、読めないか形が違えば `UNREADABLE`。"""
    try:
        stat = (_PROC / str(pid) / "stat").read_text(encoding="utf-8").strip()
    except (FileNotFoundError, ProcessLookupError):  # noqa: NDF401 ファイル: プロセスが無い
        return None
    except OSError:  # 照会できない（アクセス拒否など）。無いとは決めない
        return UNREADABLE
    fields = stat.rsplit(")", 1)[1].split() if ")" in stat else []
    return fields[19] if len(fields) > 19 else UNREADABLE


def machine_identity() -> Optional[dict[str, str]]:
    """組の番号が意味を持つ範囲: ホスト名・OS の起動の識別値・PID の名前空間・識別値の種類（`clock`）。読めなければ None。

    Linux は boot_id と PID の名前空間（`ticks`）。`/proc` の無い OS（macOS）は psutil の boot_time と名前空間 `-`（`wall`）。
    Linux で boot_id か名前空間を読めなければ None（名前空間を調べずに `-` と比べると、別の名前空間の組を止めうる）。
    """
    host = socket.gethostname()
    if _linux():
        boot_id = _proc_line(_PROC / "sys/kernel/random/boot_id")
        try:
            namespace = os.readlink(_PROC / "self/ns/pid")
        except OSError:  # noqa: NDF401 ファイル: 名前空間を読めなければ範囲を決められない
            return None
        return {"host": host, "boot": boot_id, "pid_ns": namespace, "clock": EXACT} if boot_id else None
    try:
        return {"host": host, "boot": f"{psutil.boot_time():.0f}", "pid_ns": "-", "clock": WALL}
    except (OSError, psutil.Error):  # noqa: NDF401 外部コマンド: OS の起動時刻を読めなければ確かめられない
        return None


def leader_start(pid: int) -> Optional[str]:
    """プロセス `pid` の起動時刻。`/proc` があれば clock tick、無ければ psutil の create_time。

    プロセスが無ければ None、照会できなければ（アクセス拒否など）`UNREADABLE`。
    """
    if _linux():
        return _linux_start(pid)
    try:
        return f"{psutil.Process(pid).create_time():.3f}"
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: プロセスが無い
        return None
    except (psutil.Error, OSError):  # 照会できない。無いとは決めない
        return UNREADABLE


def process_identity(pid: int) -> Optional[dict[str, str]]:
    """組の先頭 `pid` を後で同じものと確かめる値: `machine_identity` と先頭の起動時刻。1 つでも読めなければ None。"""
    here, start = machine_identity(), leader_start(pid)
    return {**here, "start": start} if here is not None and start not in (None, UNREADABLE) else None


@dataclass(frozen=True)
class GroupProbe:
    """残った組を確かめる関数: 組に成員が残るか・今の `machine_identity`・先頭の起動時刻。テストが差し替える。"""

    alive: Callable[[int], bool] = process_group.group_alive
    machine: Callable[[], Optional[dict[str, str]]] = machine_identity
    start: Callable[[int], Optional[str]] = leader_start


def leftover_action(pgid: int, owner: object, probe: GroupProbe) -> str:
    """前の回の組 `pgid` をどうするか: `stop`（前の回の組と確かめた）・`drop`（前の回の組はもう無い）・`unknown`（確かめられない）。

    1. 記録のホスト・PID の名前空間・識別値の種類が今と違えば、ここから組を見ても意味が無いので `unknown`
    2. 同じ範囲で組に成員が残っていなければ `drop`
    3. POSIX では、組に成員が残る間はその番号を新しいプロセスに使わない。OS の起動が同じで、先頭が終わって子孫だけが
       残るか、先頭の起動時刻が同じなら `stop`。先頭を照会できない（`UNREADABLE`）ときは、終わったとは決めず `unknown`
    4. OS の起動か先頭の起動時刻が違うとき、時計の補正で変わらない値（`ticks`）なら `drop`、変わりうる値（`wall`）なら `unknown`
    """
    here = probe.machine()
    if not isinstance(owner, Mapping) or here is None:
        return "unknown"
    if any(owner.get(k) != here[k] for k in ("host", "pid_ns", "clock")):
        return "unknown"
    if not probe.alive(pgid):
        return "drop"
    exact = here["clock"] == EXACT
    if owner.get("boot") != here["boot"]:
        return "drop" if exact else "unknown"
    start = probe.start(pgid)
    if start == UNREADABLE:
        return "unknown"
    if start is None or start == owner.get("start"):
        return "stop"
    return "drop" if exact else "unknown"


class Guard:
    """SIGTERM を受けたら、動いている suite の組へ猶予なしで SIGKILL を送ってから `SystemExit` を上げる見張り。

    `track` は `slots.run_command` の `on_start` へ渡し、組の番号と確かめる値を `running.json` へ書く。起動の途中（`spawning`
    の間で、まだ組を知らない時）に受けた SIGTERM は、`track` が組を知った直後に組を止めて終わる（起動した suite を残さない）。
    """

    def __init__(self, log_dir: Path, kill: Callable[[int, int], None], identify: Identify) -> None:
        self.log_dir, self.kill, self.identify = log_dir, kill, identify
        self.pgid: Optional[int] = None
        self.spawning = False
        self.pending: Optional[int] = None

    def track(self, proc: subprocess.Popen) -> None:
        self.pgid = proc.pid  # suite は自分のセッションで起動するので、組の番号は pid と同じ
        if self.pending is not None:
            self._exit(self.pending)
        body = {"pgid": proc.pid, "group_owner": self.identify(proc.pid)}
        _running_file(self.log_dir).write_text(json.dumps(body) + "\n", encoding="utf-8")

    def on_term(self, signum: int, _frame: object) -> None:
        if self.pgid is None and self.spawning:
            self.pending = signum  # 起動の途中。組の番号を受けたら止める
            return
        self._exit(signum)

    def _exit(self, signum: int) -> None:
        if self.pgid is not None:
            try:
                self.kill(self.pgid, signal.SIGKILL)
            except OSError:  # noqa: S110 外部コマンド: 組が既に無ければ送る先が無い
                pass
        raise SystemExit(128 + signum)


@contextmanager
def stop_on_sigterm(
    log_dir: Path, *, kill: Callable[[int, int], None] = os.killpg, identify: Identify = process_identity
) -> Iterator[Guard]:
    """囲んだ間だけ、SIGTERM を `Guard` で受ける。

    プランを実行する側は SIGTERM の 3 秒後に SIGKILL するので、`run_command` の 10 秒の猶予は待たない。
    """
    guard = Guard(log_dir, kill, identify)
    try:
        previous = signal.signal(signal.SIGTERM, guard.on_term)
    except ValueError:  # 主スレッド以外はハンドラを置けない
        previous = None
    try:
        yield guard
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


def stop_leftover(log_dir: Path, *, stop: Optional[Callable[[int], None]] = None, probe: GroupProbe = GroupProbe()) -> Optional[str]:
    """前の回が残した `running.json` の組を、前の回が起動した組と確かめられたときだけ止めてからファイルを消す。

    組の番号はホスト・PID の名前空間をまたいで一意でなく、使い回されもする（`leftover_action`）。前の回の組がもう無ければ
    ファイルだけを消す。確かめられないときと、ファイルが NDF の記録と確かめられない（読めない・形が違う・リンク）ときは、
    止めず消さずに、利用者に確かめてもらう文を返す（ほかは None）。
    `stop` を省けば `process_group.stop_detached_group`。
    """
    path = _running_file(log_dir)
    if not os.path.lexists(path):
        return None
    found = _load_mapping(path) if path.is_file() and not path.is_symlink() else None
    pgid = found.get("pgid") if found is not None else None
    if found is None or not isinstance(pgid, int) or isinstance(pgid, bool) or pgid <= 1:
        return (
            f"{path} は NDF の静的解析の追跡の記録と確かめられない（読めないか形が違うかリンク）ので、消さず上書きしない。"
            "中身を確かめて消すか移してから打ち直す"
        )
    action = leftover_action(pgid, found.get("group_owner"), probe)
    if action == "unknown":
        return (
            f"前の回の静的解析の suite（プロセスの組 {pgid}）が動いているかもしれないが、前の回が起動したものか確かめられない"
            f"（別のホストか PID の名前空間で起動したか、記録が古い）。止まっていることを確かめてから {path} を消して打ち直す"
        )
    if action == "stop":
        if stop is None:
            process_group.stop_detached_group(pgid)
        else:
            stop(pgid)
    path.unlink(missing_ok=True)
    return None


def _with_tracking(runner: Runner, guard: Guard, log_dir: Path) -> Runner:
    """suite の起動を `guard` へ知らせ、上限をスロットの待ちから数え、終わったら `running.json` を消す `Runner`。"""

    def run(command: str, cwd: Path, timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        guard.pgid, guard.spawning = None, True
        try:
            launch = slots.Launch(on_start=guard.track, count_wait=True, interrupted=lambda: guard.pending is not None)
            return runner(command, cwd, timeout, launch=launch, **kwargs)
        finally:
            guard.pgid, guard.spawning = None, False
            _running_file(log_dir).unlink(missing_ok=True)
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
class Tools:
    """`_lint` が使う起動・時計・木の照会の関数と、期限を数え始めた時刻（`clock` の時刻）。"""

    runner: Runner
    clock: Callable[[], float]
    probe: Probe
    start: float
    allow: Optional[Allow] = None


def _lint(a: argparse.Namespace, cwd: Path, project: Mapping[str, Any], tools: Tools) -> int:
    runner, clock, start = tools.runner, tools.clock, tools.start
    test = project.get("test") if isinstance(project.get("test"), Mapping) else {}
    suites = scoped.lint_suites(test)
    causes_log = Path(a.causes_log)
    log_dir = Path(a.log_dir)
    unsure = stop_leftover(log_dir)  # 検査の対象が無くなっていても、前の回から残った suite を止める
    if unsure is not None:
        return _emit_lint(a, result.stopped(TOOL, "precondition", unsure), causes_log)
    twice = _names_twice(suites)
    if twice:
        return _emit_lint(
            a, result.stopped(TOOL, "invalid", f"静的解析の suite の名前が重なっている: {', '.join(shown(n) for n in twice)}"), causes_log
        )
    if not suites:
        return _emit_lint(a, result.result(TOOL, OK, "静的解析の suite が無い", metrics={"runs": 0}), causes_log)
    advisory = means.lint_advisory_suites(project)
    timeout = means.lint_suite_limit(project)
    tree = tools.probe(cwd)
    key = stamp_of(tree, suites, timeout, stamp_secret(log_dir) if tree is not None else None)
    soft = frozenset(i for i, s in enumerate(suites, 1) if s.name in advisory)
    reused = passed_before(log_dir, key, soft) if key is not None else None
    if key is not None and reused is not None:
        prune_runs(log_dir, [reused.run_dir], limit=None)
        return _emit_lint(a, reused_result(reused, key), causes_log)
    raw = test.get("suites")
    declared_suites = [s for s in raw if isinstance(s, Mapping)] if isinstance(raw, list) else []
    run_dir = next_run_dir(log_dir)
    prune_runs(log_dir, [run_dir, *_stamped_dir(log_dir)], limit=keep_runs())
    with stop_on_sigterm(log_dir) as guard:
        env = slots.allowed_env(os.environ, allow=tuple((tools.allow or default_branch_env_allow)(cwd)))
        box = Session(cwd, run_dir, declared_suites, _with_tracking(runner, guard, log_dir), clock, env)
        ran = run_lint_suites(suites, box, timeout, deadline=start + step_budget(), advisory=advisory)
    seen = {r.suite for r in ran}
    unrun = [s.name for s in suites if s.name not in advisory and s.name not in seen]
    found = as_lint(verdict(ran, run_dir, timeout, clock() - start, unrun=unrun))
    ok = found["status"] == "ok"
    (run_dir / RESULT_COPY).write_text(json.dumps(found, ensure_ascii=False) + "\n", encoding="utf-8")
    _publish(a, found, causes_log, lambda: write_stamp(log_dir, key, run_dir, ok=ok))
    if ok:
        prune_runs(log_dir, [run_dir], limit=None)  # 前の回の消去は、合格の後処理がすべて済んでから
    else:
        drop_stamp(log_dir)  # 前の合格の記録は、この回の結果が見えてから消す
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
    lint_pending.reclaim_stale(Path(a.log_dir) / STAMP_FILE)  # 同じく、仮の合格の記録と書きかけの HMAC のキー（同じ保存先）
    try:
        out.unlink(missing_ok=True)
        read = declared.read_ndf_settings(cwd)
    except declared.NdfSettingsError as exc:
        return _emit_stopped(a, result.stopped(TOOL, "invalid", f"設定 {exc.path} を読めない: {exc.cause}"))
    except OSError as exc:
        return _emit_stopped(a, _os_failure(exc))
    project = read[1] if read is not None and isinstance(read[1], Mapping) else {}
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
