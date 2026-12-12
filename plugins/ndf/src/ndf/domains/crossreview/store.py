"""状態ファイルと修正の結果ファイル（#2770）。

PR を巻き直す（閉じて新しい番号で出し直す）と、状態ファイルは元の番号のまま残る。番号の規則は 1 つにする:

- 状態ファイル・修正の結果ファイルの名前と、修正担当へ渡す指示の番号は、元の番号（`origin_pr`）にそろえる
- 状態ファイルは今の番号（`current_pr`）を持つ。今の番号を渡されたら、`current_pr` の当たる状態ファイルを引く
- 修正の結果は、元の番号と今の番号のどちらの名前・中の `pr` でも受ける（巻き直しの前に起動した修正担当が
  今の番号で書いても読み飛ばさない）

状態ファイルが壊れていれば `StateBroken` を投げる（既定の保存先や空の状態へ倒さない）。入り口（`cli` のコマンド）が
`open_state` で開くときだけ、進みを復元できない状態ファイルを退避して空の状態から始める（#4850 の決定 12）。

保存先は PR ごとに 1 つ（#4850 の決定 1）: 保存先の表の行 `cross-review-state` の下の `<所有者>/<リポジトリ>/pr-<元の番号>/`。
今の番号から元の番号は、番号の対応のファイル `aliases/pr-<今の番号>.json` で引く（ほかの PR の状態ファイルは開かない）。
同じ PR の状態を読んでから書き換えるまでの処理は、入り口で `state_lock` を取って 1 つにする（不変条件 I6）。

既定の配置では、状態ファイルの無い PR は 11.0.54 までの保存先（プランの作業場所の下の `progress-work/`）の状態ファイルからも元の
番号を引き（移すのは `migration`。決定 13）、`run` の始めに古い保存先を消す（`sweep`。決定 1）。
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import cli
from ndf.adapters import git, git_untracked
from ndf.contracts import limits
from ndf.core import places
from ndf.core.converge import workspace, worktree
from ndf.domains.crossreview import repo

STATE_NAME = "cross-review-pr{pr}-state.json"
FIX_RESULT_NAME = "fix-pr{pr}-result.json"
# PR の保存先の下の、レビューの専用の作業場所（`isolated`。#4912）
WORK_NAME = "work-pr{pr}"
# 専用の作業場所に残ったもの（載せ直さない修正など）を日時ごとに保存するディレクトリ
LEFTOVER_NAME = "leftover-pr{pr}"
# 専用の作業場所の lock に書く作業の名前
WORK_TOOL = cli.tool_of(f"{__package__}.cli")
# 配置の根からの、PR の保存先・番号の対応のファイル・ロックのファイルの相対パス
PR_DIR = "pr-{pr}"
ALIAS_NAME = "aliases/pr-{pr}.json"
LOCK_NAME = "locks/pr-{pr}.lock"
# 状態のロックを待つ上限の方針の名前と、取り直しを試す間隔の秒・元の番号が変わったときに取り直す回数
STATE_LOCK = "cross-review.state-lock"
LOCK_POLL = 0.5
RELOCK_ATTEMPTS = 3
# 古い保存先を残す日数の方針の名前と、PR の状態を照会した日時を書く保存先の中のファイル
KEEP_DAYS = "cross-review.state-keep-days"
SWEPT_NAME = "swept.json"
SWEPT_AT = "checked_at"
# 進みを復元できない状態ファイルを退避する名前に足す語（`<元の名前の幹>-broken-<時刻>.json`）
BROKEN_MARK = "-broken-"
# 状態ファイルのキー
ORIGIN_KEY = "pr"
CURRENT_KEY = "current_pr"
# `current_pr` を書いた回数（番号の対応のファイルの `seq` と比べ、止まった番号の更新を見分ける）
CURRENT_SEQ = "current_seq"
ALIAS_SEQ = "seq"
REPO_KEY = "target_repo"
ROUNDS = "rounds"
REVIEWED = "reviewed_sections"
# `reviewed_sections` のセクションを読んだときの MVV を見分ける値（#4076）
REVIEWED_MVV = "reviewed_mvv"
# `reviewed_sections` のセクションを読んだときの比較元のブランチ（PR のマージ先に合わせる起動だけが比べる。#3702）
REVIEWED_BASE_BRANCH = "reviewed_base_branch"
# `reviewed_sections` を読んだときの差分の起点（`--base` と HEAD の merge-base の SHA。起点が違えば、2 つの起点で本文が同じセクションだけ引き継ぐ。#3702・PR 4638 の r4-1・r5-1）
REVIEWED_BASE_COMMIT = "reviewed_base_commit"
FINDINGS = "findings"
# 相手役の結果を受け取り、まだラウンドの記録にしていないラウンド（判定役の待ちで中断した打ち直しが使う。#4363）
PENDING_REVIEW = "pending_review"
# MVV の記録を書けなかった原因（保存先のパスを含むので手元だけに残す。書けたら消す。#4076）
MVV_RECORD_ERROR = "mvv_record_error"
# 直した通常の指摘を MVV の記録の保留と照らし終えた状態（`{"pr": <番号>, "at": <時刻>, "size": <バイト位置>, "keys": [...]}`）。
# `at` より前に直した指摘は次の起動で照らし直さない。`keys` は `size` まで読んだ記録での保留の候補で、次の起動は `size` より後に
# 足された行だけを読んで更新し、候補に無いキーの直しでは記録をロックしない（`mvv.HoldIndex`。#3959）
MVV_FIXES_CHECKED = "mvv_fixes_checked"


class StateBroken(Exception):
    """状態ファイルか結果ファイルが JSON の辞書として読めない。"""


class FixResultMismatch(Exception):
    """修正の結果ファイルの `pr` が、元の番号とも今の番号とも合わない。"""


class StateUnavailable(Exception):
    """状態を今は開けない（前提の欠け。何も書かずに止まり、打ち直せば続きから始まる）。"""


class StateUnreadable(StateUnavailable):
    """状態の保存先・状態ファイル・番号の対応のファイルを開けない（`OSError`。退避しない）。"""


class LockTimeout(StateUnavailable):
    """状態のロックを上限の秒まで待っても取れない。"""


class LockMisuse(Exception):
    """実装の誤り: 同じプロセスが同じ元の番号のロックをもう一度取ろうとしたか、ロックの文脈と違う PR の状態を書こうとした。"""


class Layout(NamedTuple):
    """状態の保存先の配置。`base` は既定の配置なら `<根>/<所有者>/<リポジトリ>`、`--state-dir` の配置ならその値。
    `explicit` が真なら、PR の保存先はどの番号でも `base` そのもの。`main`（メインディレクトリ）と `slug`（小文字の
    `<所有者>/<リポジトリ>`）は既定の配置だけが持ち、11.0.54 までの状態を探すときと掃除が使う。"""

    base: Path
    explicit: bool
    main: Optional[Path] = None
    slug: str = ""

    def pr_dir(self, pr: int) -> Path:
        return self.base if self.explicit else self.base / PR_DIR.format(pr=pr)

    def state_path(self, pr: int) -> Path:
        return self.pr_dir(pr) / STATE_NAME.format(pr=pr)

    def alias_path(self, pr: int) -> Path:
        return self.base / ALIAS_NAME.format(pr=pr)

    def lock_path(self, pr: int) -> Path:
        return self.base / LOCK_NAME.format(pr=pr)


class Held(NamedTuple):
    """ロックの文脈（取った元の番号・開いたロックのファイル）。状態を書く内部の関数はこれを受け取る。"""

    origin_pr: int
    fd: int
    path: Path


class Opened(NamedTuple):
    """ロックの下で開いた状態と、退避・番号の更新の続きの注意（結果 JSON の `warnings` へ載せる）。"""

    ref: "StateRef"
    data: dict[str, Any]
    warnings: tuple[str, ...]


class StateRef(NamedTuple):
    """元の PR 番号・今の PR 番号・状態ファイルのパス（まだ無ければ元の番号の名前のパス）。"""

    origin_pr: int
    current_pr: int
    path: Path

    @property
    def numbers(self) -> frozenset[int]:
        return frozenset((self.origin_pr, self.current_pr))


def read_object(path: Path) -> dict[str, Any]:
    """JSON の辞書を読む。無い・壊れている・辞書でなければ `StateBroken`。"""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise StateBroken(f"{path} を読めない: {exc}") from None
    if not isinstance(found, dict):
        raise StateBroken(f"{path} が JSON の辞書でない")
    return found


def write_object(path: Path, value: dict[str, Any]) -> None:
    """一時の名前へ書いてから置き換える（読む側に書きかけを見せない。打ち直しても同じ中身）。PR に届いていないコミットの文書の名前や
    本文を含むので、umask や前のファイルの権限によらず所有者だけが読める権限（`mkstemp` の 0600）で置く。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with open(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(value, ensure_ascii=False, sort_keys=True))
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _ref_of(path: Path, data: dict[str, Any], fallback: int) -> StateRef:
    origin = data.get(ORIGIN_KEY, fallback)  # noqa: NDF502 ファイル: 古い状態ファイルは番号のキーを持たない
    current = data.get(CURRENT_KEY, origin)  # noqa: NDF502 ファイル: 巻き直していなければ今の番号は元の番号
    if type(origin) is not int or type(current) is not int:
        raise StateBroken(f"{path} の {ORIGIN_KEY}・{CURRENT_KEY} が整数でない")
    return StateRef(origin, current, path)


def state_pr(state_dir: Path, pr: int) -> StateRef:
    """PR の保存先の中の `pr` の名前の状態ファイルを引く（ほかのファイルは開かない）。まだ無ければ `pr` を元の番号にした参照。"""
    own = state_dir / STATE_NAME.format(pr=pr)
    if own.is_file():
        return _ref_of(own, read_object(own), pr)
    return StateRef(pr, pr, own)


def layout_for(state_dir: Optional[Path], repo_slug: str, main: Path) -> Layout:
    """`--state-dir` があればそれを PR の保存先そのものにし、無ければ表の行 `cross-review-state` の下の
    `<所有者>/<リポジトリ>`（小文字）を根にした配置。`repo_slug` の部品が `.`・`..`・パスの区切りなどで保存先の外を
    指しうる形なら `repo.RepoUnresolved`。"""
    if state_dir is not None:
        return Layout(state_dir, True)
    slug = repo.require_valid(repo_slug, "対象").lower()
    owner, _, name = slug.partition("/")
    return Layout(main / places.relpath("cross-review-state") / owner / name, False, main, slug)


def _contents(path: Path, what: str) -> Optional[bytes]:
    """ファイルの中身。無ければ None。開けなければ `StateUnreadable`（一時的な失敗で退避しない。決定 12）。"""
    try:
        return path.read_bytes()
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いファイルは無いと返し、呼び手が空の状態か対応が無いものとして扱う
        return None
    except OSError as exc:
        raise StateUnreadable(f"{what} {path} を開けない: {exc}。直してから同じコマンドを打ち直す") from exc


def _alias(layout: Layout, pr: int, notes: Optional[list[str]]) -> Optional[dict[str, Any]]:
    """番号の対応のファイルの中身（元の番号が整数のものだけ）。読めない中身は注意に載せて None。"""
    path = layout.alias_path(pr)
    raw = _contents(path, "番号の対応のファイル")
    if raw is None:
        return None
    try:
        found = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        found = None
    if not isinstance(found, dict) or type(found.get(ORIGIN_KEY)) is not int:
        if notes is not None:
            notes.append(f"番号の対応のファイル {path} を読めないので、対応が無いものとして PR #{pr} の状態を引いた")
        return None
    return found


# --- 11.0.54 までの状態ファイルを探す（#4850 の決定 13。移すのは `migration`） ---------------------------


class Candidate(NamedTuple):
    """11.0.54 までの状態ファイルの 1 つ。"""

    path: Path
    data: dict[str, Any]
    mtime: float

    @property
    def ref(self) -> StateRef:
        origin = self.data.get(ORIGIN_KEY)
        current = self.data.get(CURRENT_KEY, origin)  # noqa: NDF502 ファイル: 巻き直していなければ今の番号は元の番号
        return StateRef(origin if type(origin) is int else 0, current if type(current) is int else 0, self.path)


def plan_work_dirs(layout: Layout) -> Optional[Path]:
    """11.0.54 までの状態を探すディレクトリ（プランの作業場所の根）。`--state-dir` の配置か、git の外か、無ければ None。"""
    if layout.explicit or layout.main is None:
        return None
    # 進行の読み込みは重いので、移す元を探すときだけ読む
    from ndf.progress import run_view

    try:
        root = places.resolve(places.STATE, layout.main)
    except (OSError, places.PlaceError):  # noqa: NDF401 外部コマンド: git の外には移す元が無い
        return None
    found = run_view.work_root(root, "").parent
    return found if found.is_dir() else None


def legacy_candidates(layout: Layout, paths: Iterable[Path], notes: Optional[list[str]] = None) -> list[Candidate]:
    """読めて、対象のリポジトリが配置と同じ候補。読めないファイルは注意に載せて外す。"""
    found = []
    for path in sorted(paths):
        try:
            data, mtime = read_object(path), path.stat().st_mtime
        except (StateBroken, OSError) as exc:
            if notes is not None:
                notes.append(f"11.0.54 までの状態ファイル {path} を読めないので移さない: {exc}")
            continue
        slug = repo_of(data)
        if slug is not None and slug.lower() == layout.slug:
            found.append(Candidate(path, data, mtime))
    return found


def _file_matches(path: Path, needle: re.Pattern[bytes]) -> bool:
    """ファイルの中身に `needle` があるか。読めないファイルは候補にしない。"""
    try:
        return needle.search(path.read_bytes()) is not None
    except OSError:  # noqa: NDF401 ファイル: 読めないファイルは候補にしない
        return False


def _legacy_origin(layout: Layout, pr: int) -> int:
    """11.0.54 までの状態ファイルから引いた元の番号。当たらなければ渡された番号。名前の当たらないときだけ、今の番号が
    渡された番号のファイル（巻き直した PR）を中身の文字列で絞ってから読む。"""
    root = plan_work_dirs(layout)
    if root is None or legacy_candidates(layout, root.rglob(STATE_NAME.format(pr=pr))):
        return pr
    needle = re.compile(rb'"%s"\s*:\s*%d\b' % (CURRENT_KEY.encode(), pr))
    rewound = [path for path in root.rglob(STATE_NAME.format(pr="*")) if _file_matches(path, needle)]
    found = [c for c in legacy_candidates(layout, rewound) if c.data.get(CURRENT_KEY) == pr and c.ref.origin_pr]
    return max(found, key=lambda c: c.mtime).ref.origin_pr if found else pr


def resolve(layout: Layout, pr: int, notes: Optional[list[str]] = None) -> StateRef:
    """渡された番号から元の番号の状態ファイルを決める（ロックは取らない）。今の番号は渡された番号を仮に置く（確かな値は
    `open_state` が状態ファイルから読む）。読むのは渡された番号の対応のファイル 1 つだけで、ほかの PR の状態ファイルは開かない。
    どちらにも当たらなければ、11.0.54 までの状態ファイルから元の番号を引く（まだ無いパスを返し、`open_state` が移す）。"""
    own = layout.state_path(pr)
    if own.is_file():
        return StateRef(pr, pr, own)
    alias = _alias(layout, pr, notes)
    if alias is not None:
        origin = alias[ORIGIN_KEY]
        target = layout.state_path(origin)
        if target.is_file():
            return StateRef(origin, pr, target)
    origin = _legacy_origin(layout, pr)
    return StateRef(origin, pr, layout.state_path(origin))


# このプロセスが持っている状態のロックのファイル（同じロックを自分で待たない）
_HELD: set[Path] = set()


def _owner(path: Path) -> str:
    """ロックのファイルに書かれたオーナー（コマンド・プロセスの番号・取った時刻）。読めなければ「不明」。"""
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: オーナーは停止理由の補足で、読めなくても止まり方は変わらない
        return "不明"
    if not isinstance(found, dict):
        return "不明"
    return f"{found.get('command')}（プロセス {found.get('pid')}・{found.get('at')} に取得）"


def _flock_until(fd: int, path: Path, pr: int, deadline: float, clock: Callable[[], float], sleep: Callable[[float], None]) -> None:
    """開いたロックのファイルの排他を、取れるか上限の時刻まで取り直す。上限を過ぎたらファイルを閉じて `LockTimeout`。"""
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if clock() >= deadline:
                os.close(fd)
                raise LockTimeout(
                    f"PR #{pr} の状態のロック {path} を待つ上限を過ぎた（オーナー: {_owner(path)}）。"
                    "オーナーの処理が終わってから同じコマンドを打ち直す"
                ) from None
        sleep(LOCK_POLL)


def _take_lock(path: Path, pr: int, deadline: float, clock: Callable[[], float], sleep: Callable[[float], None]) -> int:
    """ロックのファイルを開いて排他を取る。掃除で消されたファイルを開いていれば、開き直して取り直す（待つ上限は通算）。"""
    while True:
        try:
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as exc:
            raise StateUnreadable(f"状態のロックのファイル {path} を開けない: {exc}") from exc
        _flock_until(fd, path, pr, deadline, clock, sleep)
        try:
            same = os.fstat(fd).st_ino == os.stat(path).st_ino
        except FileNotFoundError:
            same = False
        if same:
            return fd
        os.close(fd)


def _release(fd: int) -> None:
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)


@contextlib.contextmanager
def state_lock(
    layout: Layout,
    pr: int,
    command: str,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[Held]:
    """元の番号のロックを取る。取った後に引き直し、元の番号が変わっていれば取り直す（3 回まで）。ロックのファイルには
    オーナー（コマンド・プロセスの番号・取った時刻）を書く。同じプロセスが同じロックを持っていれば待たずに `LockMisuse`。"""
    deadline = clock() + limits.value(STATE_LOCK, "lock")
    try:
        layout.lock_path(pr).parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StateUnreadable(f"状態の保存先 {layout.base} を作れない: {exc}") from exc
    for _ in range(RELOCK_ATTEMPTS):
        origin = resolve(layout, pr).origin_pr
        path = layout.lock_path(origin)
        if path in _HELD:
            raise LockMisuse(f"このプロセスは PR #{origin} の状態のロックをすでに持っている（入り口を内側から呼んだ）")
        fd = _take_lock(path, origin, deadline, clock, sleep)
        if resolve(layout, pr).origin_pr == origin:
            break
        _release(fd)
    else:
        raise LockTimeout(f"PR #{pr} の元の番号が取り直しの間に変わり続けた。同じコマンドを打ち直す")
    owner = {"command": command, "pid": os.getpid(), "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    os.ftruncate(fd, 0)
    os.pwrite(fd, json.dumps(owner).encode("utf-8"), 0)
    _HELD.add(path)
    try:
        yield Held(origin, fd, path)
    finally:
        _HELD.discard(path)
        _release(fd)


def progress_broken(data: Any) -> Optional[str]:
    """進みを復元できない内容（決定 12 の表の 1 行目）なら理由、復元できれば None。"""
    if not isinstance(data, dict):
        return "JSON のオブジェクトでない"
    if any(key in data and type(data[key]) is not int for key in (ORIGIN_KEY, CURRENT_KEY)):
        return f"{ORIGIN_KEY}・{CURRENT_KEY} が整数でない"
    if ROUNDS in data and not isinstance(data[ROUNDS], list):
        return f"{ROUNDS} が並びでない"
    rounds = list_of(data, ROUNDS)
    numbers = [r.get("round") if isinstance(r, dict) else None for r in rounds]
    if numbers != list(range(1, len(rounds) + 1)):
        return "ラウンドの番号が 1 から 1 つずつ増えていない"
    return None


def _set_aside(path: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    moved = path.with_name(f"{path.stem}{BROKEN_MARK}{stamp}{path.suffix}")
    os.replace(path, moved)
    return moved


def open_state(held: Held, layout: Layout, pr: int) -> Opened:
    """ロックの下で状態を開く。進みを復元できない状態ファイルは退避して空の状態から始め、止まった番号の更新の続きを書く。
    状態ファイルが無ければ元の番号だけを持つ空の状態。開けなければ `StateUnreadable`（退避しない）。"""
    notes: list[str] = []
    ref = resolve(layout, pr, notes)
    if ref.origin_pr != held.origin_pr:
        raise LockMisuse(f"PR #{ref.origin_pr} の状態を PR #{held.origin_pr} のロックで開こうとした")
    empty: dict[str, Any] = {ORIGIN_KEY: ref.origin_pr, **({CURRENT_KEY: pr} if pr != ref.origin_pr else {})}
    raw = _contents(ref.path, "状態ファイル")
    if raw is None:
        return Opened(StateRef(ref.origin_pr, pr, ref.path), empty, tuple(notes))
    try:
        data: Any = json.loads(raw.decode("utf-8"))
        reason = progress_broken(data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        reason = "JSON として読めない"
    if reason is not None:
        moved = _set_aside(ref.path)
        notes.append(
            f"状態ファイル {ref.path} は{reason}ので {moved.name} へ退避し、ラウンドの進みを読めないので 1 ラウンド目（全差分）から始めた"
        )
        return Opened(StateRef(ref.origin_pr, pr, ref.path), empty, tuple(notes))
    if pr != ref.origin_pr:
        alias = _alias(layout, pr, None)
        seq = alias.get(ALIAS_SEQ) if alias is not None else None
        if type(seq) is int and seq > data.get(CURRENT_SEQ, 0):  # noqa: NDF502 ファイル: 巻き直していなければ書いた回数は 0
            data[CURRENT_KEY], data[CURRENT_SEQ] = pr, seq
            write_locked(held, ref, data)
            notes.append(f"PR #{ref.origin_pr} の今の番号の更新が途中で止まっていたので、今の番号を #{pr} に直した")
    return Opened(_ref_of(ref.path, data, ref.origin_pr), data, tuple(notes))


# --- 古い保存先の掃除（#4850 の決定 1） -----------------------------------------------------


def _recent(value: Optional[float], now: datetime, keep: timedelta) -> bool:
    return value is not None and now.timestamp() - value <= keep.total_seconds()


def _updated(directory: Path) -> float:
    """保存先の最後の更新の時刻（照会の記録は数えない）。"""
    times = [p.stat().st_mtime for p in directory.iterdir() if p.name != SWEPT_NAME]
    return max(times) if times else directory.stat().st_mtime


def _checked(directory: Path) -> Optional[float]:
    """PR の状態を前に照会した時刻。記録が無いか読めなければ None。"""
    try:
        return datetime.fromisoformat(str(read_object(directory / SWEPT_NAME)[SWEPT_AT])).timestamp()
    except (StateBroken, KeyError, ValueError):  # noqa: NDF401 ファイル: 記録が無ければ照会する
        return None


def _try_lock(path: Path) -> Optional[int]:
    """待たずに取った状態のロック。ほかの処理か自分が持っていれば None。"""
    if path in _HELD:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _landed_commits(data: Mapping[str, Any]) -> set[str]:
    """状態の記録にある、PR に届いたコミット（読んだ head と、送った修正）。"""
    rounds = [r for r in list_of(data, ROUNDS) if isinstance(r, dict)]
    fixes = [f for r in rounds for f in (r.get("fix"), *list_of(r, "test_fixes")) if isinstance(f, dict)]
    return {str(c) for c in (*(r.get("head") for r in rounds), *(f.get("pushed") for f in fixes)) if c}


def _not_ours(directory: Path, origin: int) -> Optional[str]:
    """保存先を消すと失う、NDF が作ったと確かめられないものと、専用の作業場所にしか無い変更の説明（無ければ None）。"""
    work = work_path(directory, origin)
    saved = leftover_path(directory, origin)
    if saved.is_dir() and any(saved.iterdir()):
        return f"レビューの同期で退避した、PR に無いコミット・変更・ファイルが {saved} にある"
    if not work.exists():
        return None
    try:
        repo = git.Git(places.main_dir(work))
        if not workspace.made_by_ndf(repo, work, tool=WORK_TOOL, pr=origin):
            return f"{work} は NDF が作った専用の作業場所と確かめられない"
        own = git.Git(work)
        loose = [p for p in git_untracked.untracked_entries(own) if not git_untracked.regenerable(work, p)]
        others = [*worktree.dirty_tracked(own), *loose]
        if others:
            return f"専用の作業場所 {work} に、コミットしていない変更かファイルがある: {', '.join(others)}"
        head = own.rev_parse("HEAD")
        sent = head in _landed_commits(read_state(state_pr(directory, origin)))
        if not sent and own.run("rev-list", "-n", "1", head, "--not", "--remotes").strip():
            return f"専用の作業場所 {work} に、送っていないコミットがある"
    except (git.GitError, places.PlaceError, worktree.WorktreeUnregistered, StateBroken) as exc:
        return f"{work} が NDF の作ったもので、残す変更が無いと確かめられない: {exc}"
    return None


def _release_work(work: Path) -> None:
    """確かめた専用の作業場所の登録を外す。外せなければ `OSError`。"""
    if not work.exists():
        return
    try:
        done = workspace.release_workspace(git.Git(places.main_dir(work)), work)
    except (git.GitError, places.PlaceError) as exc:
        raise OSError(f"専用の作業場所 {work} を外せない: {exc}") from exc
    if not done.removed:
        raise OSError(f"専用の作業場所 {work} を外せない: {done.reason}")


def _delete_pr(layout: Layout, origin: int) -> None:
    """専用の作業場所の登録 → 保存先 → 番号の対応 → ロックのファイルの順に消す（途中で止まれば次の起動で再び候補になる）。"""
    _release_work(work_path(layout.pr_dir(origin), origin))
    shutil.rmtree(layout.pr_dir(origin))
    for alias in layout.base.glob(ALIAS_NAME.format(pr="*")):
        try:
            owner = read_object(alias).get(ORIGIN_KEY)
        except StateBroken:  # noqa: S112 ファイル: 読めない対応はどの PR のものか分からないので残す
            continue
        if owner == origin:
            alias.unlink(missing_ok=True)
    layout.lock_path(origin).unlink(missing_ok=True)


def _sweep_pr_dir(layout: Layout, origin: int, now: datetime, keep: timedelta, pr_closed: Callable[[int], Optional[bool]]) -> Optional[str]:
    """保存先 1 つの掃除。人が決めるものが残っていれば、何も動かさずに知らせる文を返す（次に確かめるのは同じ日数の後）。"""
    directory = layout.pr_dir(origin)
    if _recent(_updated(directory), now, keep) or _recent(_checked(directory), now, keep):
        return None
    fd = _try_lock(layout.lock_path(origin))
    if fd is None:
        return None
    try:
        try:
            current = _ref_of(directory, read_object(directory / STATE_NAME.format(pr=origin)), origin).current_pr
        except StateBroken:
            current = origin  # 今の番号を読めなければ元の番号の PR で決める
        closed = pr_closed(current) is True
        kept = _not_ours(directory, origin) if closed else None
        if closed and kept is None:
            _delete_pr(layout, origin)
        else:
            write_object(directory / SWEPT_NAME, {SWEPT_AT: now.isoformat()})
        return kept and f"閉じた PR #{origin} の古い状態の保存先 {directory} を消さずに残した。{kept}。必要なものを移してから消す"
    finally:
        _release(fd)


def sweep(layout: Layout, now: datetime, pr_closed: Callable[[int], Optional[bool]]) -> list[str]:
    """最後の更新から保持の日数を過ぎ、`pr_closed` が真を返した PR の保存先を消し、消せなかった・残した注意を返す。閉じていないか読めない
    （偽か None）保存先は照会の日時を書き、同じ日数が過ぎるまで照会しない。`--state-dir` の配置は掃除しない。"""
    if layout.explicit:
        return []
    keep = timedelta(days=limits.value(KEEP_DAYS, "count"))
    notes: list[str] = []
    for directory in sorted(layout.base.glob(PR_DIR.format(pr="*"))):
        number = directory.name.removeprefix(PR_DIR.format(pr=""))
        if not number.isdecimal() or not directory.is_dir():
            continue
        try:
            note = _sweep_pr_dir(layout, int(number), now, keep, pr_closed)
            notes += [note] if note is not None else []
        except OSError as exc:
            notes.append(f"古い状態の保存先 {directory} を消せない: {exc}")
    return notes


def write_locked(held: Held, ref: StateRef, data: dict[str, Any]) -> None:
    """ロックの文脈の元の番号を確かめてから状態ファイルを書く。"""
    if held.origin_pr != ref.origin_pr:
        raise LockMisuse(f"PR #{ref.origin_pr} の状態を PR #{held.origin_pr} のロックで書こうとした")
    write_object(ref.path, data)


def read_state(ref: StateRef) -> dict[str, Any]:
    """状態ファイルを読む。まだ無ければ元の番号だけを持つ空の状態。"""
    return read_object(ref.path) if ref.path.is_file() else {ORIGIN_KEY: ref.origin_pr}


def list_of(data: Mapping[str, Any], key: str) -> list[Any]:
    """キーの値が並びならその並びそのもの、ほかは空の並び。"""
    value = data.get(key)
    return value if isinstance(value, list) else []


def last_round(data: Mapping[str, Any]) -> dict[str, Any]:
    """状態の最後のラウンドの記録（rounds が並びで末尾が辞書ならその辞書そのもの、ほかは空の辞書）。"""
    rounds = list_of(data, ROUNDS)
    return rounds[-1] if rounds and isinstance(rounds[-1], dict) else {}


def record_current(held: Held, layout: Layout, ref: StateRef, current_pr: int) -> StateRef:
    """巻き直しの後の今の番号を書く。番号の対応のファイルを先に、状態ファイルの `current_pr`・`current_seq` を後に書く
    （間で止まっても、次に今の番号で開いた `open_state` が続きを書く）。"""
    data = read_state(ref)
    seq = data.get(CURRENT_SEQ, 0) + 1  # noqa: NDF502 ファイル: 巻き直していなければ書いた回数は 0
    write_object(layout.alias_path(current_pr), {ORIGIN_KEY: ref.origin_pr, ALIAS_SEQ: seq})
    data[CURRENT_KEY], data[CURRENT_SEQ] = current_pr, seq
    write_locked(held, ref, data)
    return StateRef(ref.origin_pr, current_pr, ref.path)


def state_repo(ref: StateRef) -> Optional[str]:
    """状態ファイルが持つ対象のリポジトリ。状態ファイルが無ければ None。"""
    return repo_of(read_object(ref.path)) if ref.path.is_file() else None


def target_unknown(state_dir: Path) -> str:
    """状態に対象のリポジトリ（`target_repo`）が無くて止めるときの理由と案内。"""
    return (
        f"状態の保存先 {state_dir} に対象のリポジトリ target_repo が無く、どの PR のレビューか確かめられない。"
        "今の保存先は残したまま、別の --state-dir を指定する"
    )


def repo_of(data: Mapping[str, Any]) -> Optional[str]:
    """状態が持つ対象のリポジトリ。無いか、空でない文字列でなければ None（未確認）。"""
    value = data.get(REPO_KEY)
    return value if isinstance(value, str) and value else None


def work_path(state_dir: Path, origin_pr: int) -> Path:
    """専用の作業場所のパス（元の番号の名前）。"""
    return state_dir / WORK_NAME.format(pr=origin_pr)


def leftover_path(state_dir: Path, origin_pr: int) -> Path:
    """専用の作業場所に残ったものの保存先（元の番号の名前）。"""
    return state_dir / LEFTOVER_NAME.format(pr=origin_pr)


def fix_result_path(state_dir: Path, ref: StateRef) -> Path:
    """修正担当へ渡す結果ファイルのパス（元の番号の名前）。"""
    return state_dir / FIX_RESULT_NAME.format(pr=ref.origin_pr)


def pending_fix_result(state_dir: Path, ref: StateRef) -> Optional[Path]:
    """残っている修正の結果ファイル。元の番号の名前を先に、無ければ今の番号の名前を探す。"""
    for pr in dict.fromkeys((ref.origin_pr, ref.current_pr)):
        path = state_dir / FIX_RESULT_NAME.format(pr=pr)
        if path.is_file():
            return path
    return None


def read_fix_result(path: Path, ref: StateRef) -> dict[str, Any]:
    """修正の結果を読む。中の `pr` は元の番号と今の番号のどちらでも受け、ほかの番号なら `FixResultMismatch`。"""
    found = read_object(path)
    file_pr = found.get(ORIGIN_KEY)
    if file_pr not in ref.numbers:
        raise FixResultMismatch(f"{path} の pr {file_pr!r} は元の番号 {ref.origin_pr} とも今の番号 {ref.current_pr} とも合わない")
    return found
