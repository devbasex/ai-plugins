"""子の claude を起動するアカウントの指定と、使用率のキャッシュの読み取り（#2464・#3336・#3337）。

指定は `<状態の保存先>/relay/accounts/pinned.json` に 1 つだけ持つ（`ndf relay account use <名前>`）。選ぶ順は
環境変数 `NDF_CLAUDE_ACCOUNT` → 指定 → 無し（claude の既定）で、中継の起動と supervise の子の `claude -p` は
どちらも `chosen` で選ぶ（`session_env.child_env` が子へ渡す）。指定のファイルが壊れていれば `AccountError` を
送出し、呼び出し元が理由を出して止まる（読めない指定を黙って既定へ倒さない）。

使用率は、使用率の API の取得の記録（`<アカウントの登録簿>/.usage-fetch/<名前>/<世代>.json`）だけから読む。成功した
取得が窓を丸ごと置き換え、合わせ込みはしない（API の値がそのアカウントの今の値である）。上限は過ぎていない窓のどれかが
100% 以上か、API が上限の到達（`spend_limit_reached`）を返したとき。認証の失敗で外した間は `held.json` が持ち、名前の下に
世代ごとの項目を持つ（書き手は自分の世代の項目だけを書く）。

取得の記録は登録簿の側に置き、状態の保存先の違うラッパーも同じ記録で取り直しを判定して同じ窓を読む（I16）。取得の重複は名前ごとの取得の排他（`fetch_lock`）で防ぐ。
取得（`fetch_usage`）は登録の排他を確かめと書き込みの間だけ持ち、HTTP の往復はその外で行う。トークンの値は返り・記録・
画面に出さない（C1・C2）。
"""

from __future__ import annotations

import enum
import json
import math
import os
import threading
import time
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Optional, Union

import httpx

from ndf.adapters import claude_usage, http
from ndf.contracts import facts, limits
from ndf.core import places
from ndf.domains.relay import account_decide, account_dir, account_files, account_registry, signals

NAME_RE = signals.NAME_RE
WINDOWS = account_registry.WINDOWS
SCOPED = "seven_day_scoped"  # モデル別の週の窓。窓の名前は `seven_day_scoped/<識別>`
FULL = 100.0
FETCH_LOCKS = account_files.FETCH_LOCKS  # 取得の排他の錠の保存先（起動の前の更新の確かめと同じ保存先）


class AccountError(ValueError):
    """アカウントの名前の形が違う・指定のファイルが壊れている。"""


def accounts_dir(state_dir: Path) -> Path:
    return state_dir / places.relpath("relay-accounts")


def pin_path(state_dir: Path) -> Path:
    return accounts_dir(state_dir) / "pinned.json"


def held_path(state_dir: Path) -> Path:
    return accounts_dir(state_dir) / facts.value("ndf-files", "relay-auth-held", "path")


def pinned(state_dir: Path) -> Optional[str]:
    """指定のアカウントの名前。指定が無ければ None、壊れていれば `AccountError`。"""
    path = pin_path(state_dir)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AccountError(f"アカウントの指定を読めない（{path}）: {exc}。ndf relay account clear で消してから指定し直す") from exc
    name = data.get("account") if isinstance(data, dict) else None
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise AccountError(f"アカウントの指定の形が違う（{path}）。ndf relay account clear で消してから指定し直す")
    return name


def use(state_dir: Path, name: str) -> None:
    """指定を書く。"""
    if not NAME_RE.match(name):
        raise AccountError(f"アカウントの名前の形が違う: {name}")
    signals.replace_json(pin_path(state_dir), {"account": name})


def clear(state_dir: Path) -> bool:
    """指定を消す。消したら真。"""
    path = pin_path(state_dir)
    existed = path.exists()
    path.unlink(missing_ok=True)
    return existed


def chosen(environ: Mapping[str, str], state_dir: Path) -> Optional[str]:
    """子を起動するアカウント。環境変数が先で、無ければ指定。"""
    name = environ.get("NDF_CLAUDE_ACCOUNT")
    if name and NAME_RE.match(name):
        return name
    return pinned(state_dir)


# ---------------------------------------------------------------- 使用率のキャッシュ（#3864 の決定 4）

Windows = dict[str, tuple[float, float]]  # 窓の名前 → (使用率, resets_at の Unix 秒)


def _gen(generation: str) -> str:
    """世代をファイルの名前と記録のキーにする（空文字は `_`）。`GEN_RE` の形でなければ `AccountError`（1 つのパスの要素に限る）。"""
    if not generation:
        return "_"
    if not account_registry.GEN_RE.fullmatch(generation):
        raise AccountError("登録の世代の形が違う")
    return generation


def _number(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _window(v: Any) -> Optional[tuple[float, float]]:
    if not isinstance(v, dict):
        return None
    percent, resets = _number(v.get("percent")), _number(v.get("resets_at"))
    return None if percent is None or resets is None else (percent, resets)


def _flat(windows: Any) -> Windows:
    """記録の `windows` を窓の名前ごとの対にする。形の違う窓は捨てる。"""
    if not isinstance(windows, dict):
        return {}
    got = {k: w for k in WINDOWS if (w := _window(windows.get(k))) is not None}
    scoped = windows.get(SCOPED)
    if isinstance(scoped, dict):
        got.update({f"{SCOPED}/{k}": w for k, v in scoped.items() if (w := _window(v)) is not None})
    return got


def _nested(windows: Windows) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, (percent, resets) in windows.items():
        row = {"percent": percent, "resets_at": resets}
        if k.startswith(f"{SCOPED}/"):
            out.setdefault(SCOPED, {})[k.split("/", 1)[1]] = row
        else:
            out[k] = row
    return out


def _read_json(path: Path) -> dict[str, Any]:
    """JSON の object。無い・読めない・形が違えば空（I7）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def usages(store: Path, now: float, generations: Mapping[str, str]) -> list[account_decide.Usage]:
    """登録済みアカウントの今の世代の使用率の行（`usage_rows` の行だけ）。"""
    return usage_rows(store, now, generations)[0]


def windows_of(store: Path, name: str, generation: str) -> Windows:
    """取得の記録の窓（最後に成功した取得の値。失効した窓も残す）。"""
    return _flat(_read_json(fetch_path(store, name, generation)).get("windows"))


def fetched_at(store: Path, name: str, generation: str) -> Optional[float]:
    """取得の記録の最後に成功した取得の時刻（無い・読めなければ None）。"""
    return _number(_read_json(fetch_path(store, name, generation)).get(account_registry.FETCHED_AT))


def usage_rows(store: Path, now: float, generations: Mapping[str, str]) -> tuple[list[account_decide.Usage], frozenset[str]]:
    """登録済みアカウントの今の世代の取得の記録を名前の順に読んだ行と、API が上限の到達を返した名前（#4404: API の結果だけで決める）。

    リセットの時刻を過ぎた窓は 0% として読み、上限は過ぎていない窓のどれかが 100 以上か、`spend_limit_reached` が真のとき。
    読めない・窓の無い記録は、上限の到達なら使用率の分からない上限の行（`percent` が None）、でなければ返さない。
    """
    rows, spent = [], set()
    for name in sorted(generations):
        fetched = _read_json(fetch_path(store, name, generations[name]))
        if fetched.get("spend_limit_reached") is True:
            spent.add(name)
        row = usage_row(name, fetched, now)
        if row is not None:
            rows.append(row)
    return rows, frozenset(spent)


def fetch_record(path: Path) -> dict[str, Any]:
    """取得の記録の中身（無い・読めない・形が違えば空）。"""
    return _read_json(path)


def record_time(rec: Mapping[str, Any], key: str) -> Optional[float]:
    """取得の記録の時刻のキー（`at`・`fetched_at`・`failed_at`）の値。数でなければ None。"""
    return _number(rec.get(key))


def usage_row(name: str, fetched: Mapping[str, Any], now: float) -> Optional[account_decide.Usage]:
    """取得の記録 1 件の使用率の行（`usage_rows` の 1 件分）。窓が無ければ、上限の到達なら上限の行、でなければ None。"""
    w = _flat(fetched.get("windows"))
    stop = fetched.get("spend_limit_reached") is True
    if w:
        return _windowed(name, w, now, stop)
    return account_decide.Usage(name, None, None, None, None, True) if stop else None


def _windowed(name: str, w: Windows, now: float, spent: bool) -> account_decide.Usage:
    """窓ごとの値の行。過ぎた窓は 0% で、7 日の窓が過ぎていればそのリセットの時刻は分からない（None）。

    7 日の使用率は `seven_day` と、モデル別のスロットのうち過ぎていないものの最大の、大きいほう。
    """

    def live(k: str) -> Optional[float]:
        return None if k not in w else (w[k][0] if w[k][1] > now else 0.0)

    scoped = [p for k, (p, r) in w.items() if k.startswith(f"{SCOPED}/") and r > now]
    weekly = [v for v in (live("seven_day"), *scoped) if v is not None]
    seven = max(weekly) if weekly else None
    resets = w["seven_day"][1] if "seven_day" in w and w["seven_day"][1] > now else None
    percent = max(p if r > now else 0.0 for p, r in w.values())
    full = any(p >= FULL for p, r in w.values() if r > now)
    return account_decide.Usage(name, percent, live("five_hour"), seven, resets, full or spent)


# ---------------------------------------------------------------- 外した間（世代ごとの項目）


def _entries(path: Path) -> dict[str, dict[str, dict[str, Any]]]:
    """`{"<名前>": {"<世代>": {...}}}` の形の記録。壊れていれば空、形の違う項目は捨てる。"""
    return {
        n: {g: e for g, e in v.items() if isinstance(e, dict) and _number(e.get("until")) is not None}
        for n, v in _read_json(path).items()
        if isinstance(v, dict)
    }


def _current(path: Path, generations: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """今の世代の項目だけ（名前 → 項目）。"""
    data = _entries(path)
    return {n: data[n][_gen(g)] for n, g in generations.items() if n in data and _gen(g) in data[n]}


def _rewrite(path: Path, edit: Any) -> None:
    """錠の中で読み直し、`edit(data)` で変えて置き換える。錠を取れなければ `TimeoutError`。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with signals.held(path.with_name(path.name + ".lock"), limits.seconds("relay.signal-lock")) as got:
        if not got:
            raise TimeoutError(f"記録の錠を取れない: {path}")
        data = _entries(path)
        edit(data)
        signals.replace_json(path, {n: v for n, v in data.items() if v})


def _put(path: Path, name: str, generation: str, entry: dict[str, Any], now: float) -> None:
    def edit(data: dict[str, dict[str, dict[str, Any]]]) -> None:
        for v in data.values():
            for g in [g for g, e in v.items() if e["until"] <= now]:
                del v[g]
        data.setdefault(name, {})[_gen(generation)] = entry

    _rewrite(path, edit)


def held(state_dir: Path, now: float, generations: Mapping[str, str]) -> dict[str, float]:
    """外した間の名前と終わりの時刻（終わりが `now` より後で、世代が今の登録と同じもの）。"""
    return {n: float(e["until"]) for n, e in _current(held_path(state_dir), generations).items() if e["until"] > now}


def hold(state_dir: Path, name: str, generation: str, until: float, now: float) -> None:
    """`name` の `generation` の項目だけを `until` まで外す。終わった項目は消し、ほかの世代の項目は変えない。"""
    _put(held_path(state_dir), name, generation, {"until": until}, now)


def unhold(state_dir: Path, name: str) -> None:
    """`name` の外した間を世代を問わず消す（`account use <名前>` の後）。"""
    path = held_path(state_dir)
    if name in _entries(path):
        _rewrite(path, lambda data: data.pop(name, None))


def forget(state_dir: Path, store: Path, name: str, drop: str) -> None:
    """`name` の `drop` の世代（操作した登録簿の前の世代）の外した間・取得の記録を消す。ほかの世代は残す。

    取得の排他（`fetch_lock`）と登録簿の排他の中で呼ぶ（`account_register.register`・`account_registry.unregister` の `settle`）。世代は登録
    ごとに新しいので、同じ状態の保存先を別の登録簿（`NDF_ACCOUNTS_DIR`）と共有していても、ほかの登録簿の同じ名前の記録は
    消さない。取得の排他の錠のファイル（`fetch_lock_path`）は消さない。錠を取れなければ `TimeoutError`、消せなければ `OSError`。
    """
    key = _gen(drop)
    path = held_path(state_dir)
    entries = _entries(path)
    if name in entries and key in entries[name]:
        _rewrite(path, lambda data: data[name].pop(key, None))
    _unlink_all(fetch_path(store, name, drop))


def _unlink_all(*paths: Path) -> None:
    """同じディレクトリのファイルを消し、ほかのファイルが残らなければディレクトリも消す（ほかの世代が残れば残す）。"""
    for p in paths:
        p.unlink(missing_ok=True)
    parent = paths[0].parent
    if parent.is_dir() and not any(parent.iterdir()):
        parent.rmdir()


# ---------------------------------------------------------------- 使用率の API の取得の記録と取得の排他（決定 4・I16）


def fetch_path(store: Path, name: str, generation: str) -> Path:
    """取得の記録（ファイルの表の `relay-usage-fetch`。`<登録簿>/.usage-fetch/<名前>/<世代>.json`。世代が空文字なら `_.json`）。"""
    if not account_registry.valid_name(name):
        raise AccountError(f"アカウントの名前の形が違う: {name}")
    top = PurePosixPath(facts.value("ndf-files", "relay-usage-fetch", "path")).parts[0]
    return store / top / name / f"{_gen(generation)}.json"


def fetch_lock_path(store: Path, name: str) -> Path:
    """取得の排他の錠（`<登録簿>/.fetch-locks/<名前>.lock`）。状態の保存先と世代によらず、登録簿と名前で 1 つ。"""
    if not account_registry.valid_name(name):
        raise AccountError(f"アカウントの名前の形が違う: {name}")
    return store / FETCH_LOCKS / f"{name}.lock"


@contextmanager
def fetch_lock(store: Path, name: str, wait: float) -> Iterator[bool]:
    """取得の排他を `wait` 秒まで取りにいく（取り方はこれだけ。`flock` で、オーナーが生きている間は奪えず、死ねば OS が解く）。"""
    path = fetch_lock_path(store, name)
    os.makedirs(path.parent, mode=0o700, exist_ok=True)
    with signals.held(path, wait) as got:
        yield got


def fetch_wait() -> float:
    """1 回の取得が取得の排他を持つ最長（登録・削除のコマンドと、ラッパーの終わりが待つ上限）。

    更新の POST の最長は `account_files.refresh_post_max`（期限のある取得もラッパーの見回りも同じ）。
    """
    http_s = limits.seconds("relay.usage-http")
    return http_s * 2 + account_files.refresh_post_max() + limits.seconds("claude-accounts.lock") * 4


def write_fetch(path: Path, got: claude_usage.Usage, now: float) -> None:
    """成功した取得の応答で取得の記録の窓を置き換える（取得の排他の中で呼ぶ。書き手は同時に 1 つ）。

    `error` と `failed_at` を null にし、`fetched_at` を `now` にする。`spend_limit_reached` も応答の値にする（無ければ null）。
    `at` は前の値を残す。
    """
    prev = _read_json(path)
    windows = {k: w for k, w in (("five_hour", got.five_hour), ("seven_day", got.seven_day)) if w is not None}
    if got.scoped is not None:  # 崩れていた（None）ならモデル別の窓は載せない
        windows.update({f"{SCOPED}/{ident}": (p, r) for ident, p, r in got.scoped})
    row = {
        "at": _number(prev.get("at")),
        account_registry.FETCHED_AT: now,
        "error": None,
        "failed_at": None,
        "spend_limit_reached": got.spend_limit_reached,
        "windows": _nested(windows),
    }
    os.makedirs(path.parent, mode=0o700, exist_ok=True)
    signals.replace_json(path, row)


def due_at(fetch: Path, interval: float, tried: Optional[float]) -> float:
    """取り直してよい最初の時刻（最後に試した時刻が無ければ -inf）。最後に試した時刻から `interval` 後か、その後の最初のリセット。

    最後に試した時刻は取得の記録の `at` と `tried`（このラッパーが最後にキューへ入れた時刻）の大きいほう。
    """
    tried_at = [t for t in (_number(_read_json(fetch).get("at")), tried) if t is not None]
    if not tried_at:
        return -math.inf
    last = max(tried_at)
    resets = [r for _, r in _flat(_read_json(fetch).get("windows")).values() if r > last]
    return min([last + interval, *resets])


class FetchGate:
    """停止と GET の開始と更新の予約と認証の書き込みの排他。`close` の後は GET も更新も始めない。

    ラッパーは期限を渡さずに 1 つ持つ。一覧と最初のセグメントの取得（`fetch_fresh_all`）は単調時計の期限を 2 つ渡す
    （#5215 の決定 6）。`get_until` の後は GET を、`refresh_until` の後は更新の予約・POST の開始・保留の書き戻し・
    `needs_relogin` の記録（`begin_write`）を始めない。判定は呼ばれたその場で時計を見て行う。`halt` は 2 つの期限を今へ縮める。
    """

    def __init__(
        self,
        get_until: Optional[float] = None,
        refresh_until: Optional[float] = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cv = threading.Condition()
        self._closed = False
        self._gets = 0
        self._refreshes = 0
        self._writes = 0
        self._get_until = get_until
        self._refresh_until = refresh_until
        self.monotonic = monotonic
        self.bounded = get_until is not None or refresh_until is not None

    def _before(self, until: Optional[float]) -> bool:
        return until is None or self.monotonic() < until

    def _enter(self, attr: str, until_attr: str) -> bool:
        """期限の読み取り（`until_attr` の属性）と開始の判定を同じロックの中で行う（`halt` が縮めた期限を見落とさない）。"""
        with self._cv:
            if self._closed or not self._before(getattr(self, until_attr)):
                return False
            setattr(self, attr, getattr(self, attr) + 1)
            return True

    def _leave(self, attr: str) -> None:
        with self._cv:
            setattr(self, attr, getattr(self, attr) - 1)
            self._cv.notify_all()

    def start_get(self) -> bool:
        return self._enter("_gets", "_get_until")

    def may_get(self) -> bool:
        """`start_get` と同じ判定を、送信中の GET の数を変えずに返す。"""
        with self._cv:
            return not self._closed and self._before(self._get_until)

    def end_get(self) -> None:
        self._leave("_gets")

    def begin_refresh(self) -> bool:
        return self._enter("_refreshes", "_refresh_until")

    def end_refresh(self) -> None:
        self._leave("_refreshes")

    def begin_write(self) -> bool:
        """認証の書き込み（更新の POST・保留の書き戻し・`needs_relogin` の記録）を始めてよいか。通せば `wait_started` が待つ数に入れる。

        `close` は見ない（ラッパーの `close` は予約済みの更新の終わりを待つので、予約の後の POST は今どおり送る）。
        """
        with self._cv:
            if not self._before(self._refresh_until):
                return False
            self._writes += 1
            return True

    def end_write(self) -> None:
        self._leave("_writes")

    def halt(self) -> None:
        """2 つの期限を今へ縮める（利用者の中断）。送信中の GET も予約も書き込みも待たない。"""
        with self._cv:
            now = self.monotonic()
            self._get_until = now if self._get_until is None else min(self._get_until, now)
            self._refresh_until = now if self._refresh_until is None else min(self._refresh_until, now)
            self._cv.notify_all()

    def lock_wait(self, refresh: bool) -> Optional[float]:
        """登録の排他を待つ上限の秒数。期限が無ければ None（`claude-accounts.lock` まで待つ）。"""
        if not self.bounded:
            return None
        with self._cv:
            until = self._refresh_until if refresh else self._get_until
        return None if until is None else max(0.0, until - self.monotonic())

    def wait_started(self) -> None:
        """`begin_write` が通した書き込みがすべて終わるまで待つ（送信中の GET と、予約だけの更新は待たない）。"""
        with self._cv:
            self._cv.wait_for(lambda: self._writes == 0)

    def close(self) -> None:
        """閉じたことを記録し、送信中の GET と更新の予約がどちらも 0 になるまで待つ（どちらの往復も期限を持つ）。"""
        with self._cv:
            self._closed = True
            self._cv.wait_for(lambda: self._gets == 0 and self._refreshes == 0)


# ---------------------------------------------------------------- 取得の本体とトークンの更新（決定 4・I16）

NOT_LOCAL = account_dir.NOT_LOCAL
_GO_ON = ("ok", "fresh")  # 更新の結果のうち、返った `claudeAiOauth` で GET を送るもの
_UNRECORDED = "unrecorded"  # 送る直前に `at` を書けず GET を送らなかった（取得の記録を書かない）
# 更新は成功したが新しい資格情報を認証ファイルにも保留にも残せなかった。GET を送らず取得の記録の `error` に書く
# （成功として記録しない。次の更新は旧い組で試し、取り消されていれば `needs_relogin` が立つ）
_UNSAVED = "unsaved"
# 期限のあるゲートの開始の判定か `halt` が更新を拒み、POST も `needs_relogin` の記録もしなかった（#5215 の決定 6・10）。
# `skipped` と違い、呼び手は元のトークンで GET へ進まない
REFRESH_HALTED = "halted"


class LockBusy(enum.Enum):
    """`fetch_usage` が `force` で取得の排他を取れなかった（None はほかの理由で取らなかった）。"""

    LOCK_BUSY = "lock_busy"


LOCK_BUSY = LockBusy.LOCK_BUSY


class HeldPending(enum.Enum):
    """`_ready` が、保留した資格情報の書き戻しを `begin_write` で通せず、書き戻さなかった。"""

    HELD_PENDING = "held_pending"


HELD_PENDING = HeldPending.HELD_PENDING


@dataclass(frozen=True)
class FetchTarget:
    """取るアカウント（登録簿・名前・キューへ入れたときの登録の世代）。"""

    store: Path
    name: str
    generation: str


@dataclass(frozen=True)
class FetchOptions:
    """取得の任意の指定。`transport` はテストが渡す httpx の転送、`clock` は排他の中の時刻に使う時計。"""

    transport: Optional[httpx.BaseTransport] = None
    clock: Callable[[], float] = time.time


@dataclass(frozen=True)
class _Fetch:
    """1 回の取得が引き回すもの（どのアカウントの、どの停止の排他と時計で取るか）。"""

    target: FetchTarget
    gate: FetchGate
    options: FetchOptions

    @property
    def store(self) -> Path:
        return self.target.store

    @property
    def name(self) -> str:
        return self.target.name

    @property
    def generation(self) -> str:
        return self.target.generation

    @property
    def transport(self) -> Optional[httpx.BaseTransport]:
        return self.options.transport

    def clock(self) -> float:
        return self.options.clock()

    @property
    def path(self) -> Path:
        return fetch_path(self.store, self.name, self.generation)

    def error(self, code: str) -> claude_usage.Usage:
        return claude_usage.Usage(fetched_at=self.clock(), error=code)


@dataclass(frozen=True)
class _Begun:
    """更新の (1) を通った状態。`local` は (1) の排他の中の実体、`oauth` は POST に使う `claudeAiOauth`。"""

    local: account_dir.Local
    oauth: dict[str, Any]


def _registered(store: Path, name: str) -> Optional[account_registry.Account]:
    try:
        return account_registry.load(store, name)
    except account_registry.AccountError:  # noqa: NDF401 ファイル: 壊れた登録は登録が無いとして読む（`reregistered`）
        return None


def _same_generation(f: _Fetch) -> bool:
    got = _registered(f.store, f.name)
    return got is not None and got.generation == f.generation


def _local_of(f: _Fetch) -> Union[account_dir.Local, str]:
    """設定ディレクトリと認証ファイルの実体を確かめる。共有側の設定ファイルはこのプロセス（ラッパー）の環境から解く。"""
    account = Path(os.path.abspath(account_registry.account_dir(f.store, f.name)))
    return account_dir.check_local(f.store, account, account_dir.shared_config_file(os.environ))


def _ready(f: _Fetch) -> Union[account_dir.Local, str, HeldPending]:
    """実体を確かめて保留の更新を当てる。`Local` か `not_account_local`・`kept`（保留を当てられない）。登録の排他の中で呼ぶ。

    期限のあるゲートで保留があるときは、書き戻しの前に `begin_write` を通し、通らなければ書き戻さずに `HELD_PENDING`（決定 10）。
    """
    local = _local_of(f)
    if isinstance(local, str):
        return local
    pending = f.gate.bounded and local.ids.get(account_registry.PENDING_FILE) is not None
    if pending and not f.gate.begin_write():
        return HELD_PENDING
    try:
        applied = account_dir.apply_pending(f.generation, local)
    finally:
        if pending:
            f.gate.end_write()
    if applied == "kept":
        return "kept"
    return _local_of(f) if applied == "written" else local


def _oauth_in(auth: Union[tuple[dict[str, Any], os.stat_result], str]) -> Union[dict[str, Any], str]:
    """`read_auth` の返りの `claudeAiOauth` の写し。外れれば `not_account_local`、アクセストークンが無ければ `token`。"""
    if isinstance(auth, str):
        return NOT_LOCAL if auth == NOT_LOCAL else "token"
    o = auth[0].get("claudeAiOauth")
    if not isinstance(o, dict) or not isinstance(o.get("accessToken"), str) or not o["accessToken"]:
        return "token"
    return dict(o)


def _expires(o: Mapping[str, Any], key: str = "expiresAt") -> Optional[float]:
    ms = _number(o.get(key))
    return ms / 1000 if ms is not None else None


def _live(o: Any, at: float) -> bool:
    """`at` の時計で期限内か（`relay.token-margin` の余白を含まない本当の期限）。期限の無いトークンは期限内でない。"""
    exp = _expires(o) if isinstance(o, dict) else None
    return exp is not None and exp > at


def _mark(path: Path, *, now: float, **changes: Any) -> bool:
    """取得の記録の `at`・`error` を書き換える（窓と `spend_limit_reached` は前の値を残す）。書けなければ偽。

    `error` を書くときは `failed_at` も同じ書き込みで書く（符号なら `now`、None なら None。#5215 の決定 8）。
    """
    prev = _read_json(path)
    spend, error = prev.get("spend_limit_reached"), prev.get("error")
    if "error" in changes:
        changes["failed_at"] = None if changes["error"] is None else now
    row = {
        "at": _number(prev.get("at")),
        account_registry.FETCHED_AT: _number(prev.get(account_registry.FETCHED_AT)),
        "error": error if isinstance(error, str) else None,
        "failed_at": _number(prev.get("failed_at")),
        "spend_limit_reached": spend if isinstance(spend, bool) else None,
        "windows": _nested(_flat(prev.get("windows"))),
        **changes,
    }
    try:
        os.makedirs(path.parent, mode=0o700, exist_ok=True)
        signals.replace_json(path, row)
    except OSError:  # noqa: NDF401 ファイル: 試した時刻を共有できなければ呼ばない（呼び手が None で返す）
        return False
    return True


def fetch_usage(
    target: FetchTarget,
    now: float,
    force: bool,
    gate: FetchGate,
    options: FetchOptions = FetchOptions(),
    since: Optional[float] = None,
) -> Union[claude_usage.Usage, LockBusy, None]:
    """1 つの登録済みアカウントの使用率を取り、取得の記録へ書いて返す。呼ばなかったときは None（決定 4・I16）。

    `now` はキューへ入れた時刻で、排他の中の判定と記録には使わない（その時点の `clock()` を読む）。`force` なら取り直しの
    間隔を待たない（上限を見た直後）。1 回の取得で、更新の POST は多くても 1 回、使用率の GET は多くても 2 回である。
    `force` で排他を取れなければ `LOCK_BUSY` を返す。`force` で `since`（取り直しを頼んだ時刻）以後の成功が記録にあれば、
    GET を打たずに None を返す（#5215 の決定 7）。
    """
    with fetch_lock(target.store, target.name, 0) as got:
        if not got:
            return LOCK_BUSY if force else None  # 別の取得か登録・削除のコマンドが同じアカウントの排他を持つ
        f = _Fetch(target, gate, options)
        if force and since is not None:
            done = _number(_read_json(f.path).get(account_registry.FETCHED_AT))
            if done is not None and done >= since:
                return None  # ほかのプロセスが頼んだ時刻の後に取り終えた
        return _fetch_locked(f, force)


def fetch_locked(target: FetchTarget, gate: FetchGate, options: FetchOptions) -> Optional[claude_usage.Usage]:
    """取得の排他を持つ呼び手が、間隔を待たずに 1 回取る（`account_fresh.fetch_fresh`。#5215）。"""
    return _fetch_locked(_Fetch(target, gate, options), True)


def _fetch_locked(f: _Fetch, force: bool) -> Optional[claude_usage.Usage]:
    if not force and due_at(f.path, limits.seconds("relay.usage-fetch"), None) > f.clock():
        return None  # 別のラッパーが先に試した
    o = _credentials(f)
    if o is None:
        return None
    if o == "reregistered":
        return f.error(o)  # 取得の記録を書かない
    if f.gate.bounded:
        # 期限のあるゲートでは `at` を GET のヘッダーを書き終えた後にだけ書く（`_send` の `on_send`。#5215 の決定 7）
        if isinstance(o, str) and not _mark(f.path, now=f.clock(), error=o):
            return None
    elif not _mark(f.path, now=f.clock(), at=f.clock(), error=o if isinstance(o, str) else None):
        return None
    if isinstance(o, str):
        return f.error(o)
    got = _get_with_refresh(f, o)
    return _settle(f, got) if got is not None else None


def _credentials(f: _Fetch) -> Union[dict[str, Any], str, None]:
    """(2) 登録の排他の中で世代・`needs_relogin`・実体を確かめ、`claudeAiOauth` の写しか理由の符号を返す。排他を取れなければ None。"""
    try:
        with account_registry.locked(f.store, f.name, wait=f.gate.lock_wait(False)):
            registered = _registered(f.store, f.name)
            if registered is None or registered.generation != f.generation:
                return "reregistered"
            if registered.needs_relogin:
                return "token"
            local = _ready(f)
            if local is HELD_PENDING:
                return None  # 保留の書き戻しを始められない（期限か中断の後）。GET も書き込みもしない
            if isinstance(local, str):
                return "token" if local == "kept" else local
            auth = account_dir.read_auth(local)
            o = _oauth_in(auth)
            # アクセストークンが空で更新もできない（ログインが終わった。#5215 の決定 12）。期限か中断の後は書かない（次の取得が書く）
            if o == "token" and account_dir.login_ended(auth, f.clock()) and not account_dir.in_use(f.store, f.name):
                return "token" if _relogin_gated(f) is not None else None
            return o
    except account_registry.AccountLockTimeout:  # noqa: NDF401 ファイル: 排他を取れなければ呼ばず、次の見回りで判定し直す
        return None


def _stop_after_refresh(result: str) -> Optional[str]:
    """更新の結果のうち、GET を打たずに終える理由の符号。元のトークンか返ったトークンで続けるなら None。"""
    if result in ("changed", "rejected", "rejected_in_use"):
        return "token"
    if result in ("reregistered", NOT_LOCAL, _UNSAVED):
        return result
    return None


def _get_with_refresh(f: _Fetch, o: dict[str, Any]) -> Optional[claude_usage.Usage]:
    """(4)・(5) 期限間近なら更新してから GET し、401 なら更新を 1 度だけ試して打ち直す。停止で送らなければ None。"""
    exp = _expires(o)
    refreshed = exp is None or exp - f.clock() <= limits.seconds("relay.token-margin")
    if refreshed:
        result, new = _refresh(f.target, o["accessToken"], f.gate, f.options)
        if result == REFRESH_HALTED:
            return None  # 期限か中断で更新を始めなかった。元のトークンで GET へ進まない
        stop = _stop_after_refresh(result)
        if stop is not None:
            return f.error(stop)
        if result in _GO_ON and new is not None:
            o = new
    status, got = _send(f, o)
    if status != 401 or refreshed:
        return got
    result, new = _refresh(f.target, o["accessToken"], f.gate, f.options)
    if result == REFRESH_HALTED:
        return None  # 期限か中断で更新を始めなかった。`http-401` を記録しない
    stop = _stop_after_refresh(result)
    if stop is not None:
        return f.error(stop)
    if result in _GO_ON and new is not None:
        return _send(f, new)[1]
    return got  # 更新しなかった（`skipped`・`error`）ので打ち直さずに `http-401`


def _send(f: _Fetch, o: Mapping[str, Any]) -> tuple[int, Optional[claude_usage.Usage]]:
    """送る前の確かめを通して 1 回 GET する。(状態, 結果か None（記録しない）)。

    期限の無いゲート（ラッパー）は送信の許可の直前に取得の記録の `at` を書き直す。期限のあるゲートは、接続の前は判定だけを行い、
    ヘッダーを書き始める直前（`on_start`）に GET を数えて締切を判定し、書き終えた後（`on_send`）にだけ `at` を書く（#5215 の決定 7）。
    """
    scopes = o.get("scopes")
    if isinstance(scopes, list) and claude_usage.USAGE_SCOPE not in scopes:  # `scopes` の無い記録は持つとみなす
        return -1, f.error("scope")
    started: list[bool] = []

    def before_send() -> Optional[str]:
        if not f.gate.start_get():
            return "stopped"
        started.append(True)
        at = f.clock()
        if not _live(o, at):
            return "token"
        # 送る直前に試した時刻を共有する。書けなければ別のラッパーが同じリセットを未試行と読むので送らない
        return None if _mark(f.path, now=at, at=at) else _UNRECORDED

    def may_send() -> Optional[str]:
        if not f.gate.may_get():
            return "stopped"
        return None if _live(o, f.clock()) else "token"

    def on_start() -> Optional[str]:
        if not f.gate.start_get():
            return "stopped"
        started.append(True)
        return None

    def on_send() -> None:
        at = f.clock()
        _mark(f.path, now=at, at=at, error=None)  # もう送ったので、書けなくても止めない

    http_s = limits.seconds("relay.usage-http")
    try:
        if f.gate.bounded:
            hooks = http.SendHooks(on_start, on_send)
            status, got = claude_usage.get_usage(o.get("accessToken"), f.clock(), http_s, may_send, f.transport, hooks)
        else:
            status, got = claude_usage.get_usage(o.get("accessToken"), f.clock(), http_s, before_send, f.transport)
    finally:
        if started:
            f.gate.end_get()
    return status, (None if got.error in ("stopped", _UNRECORDED) else got)


def _settle(f: _Fetch, got: claude_usage.Usage) -> claude_usage.Usage:
    """(6) 世代を確かめ直して、成功は窓を、失敗は `error` だけを取得の記録へ書く。"""
    try:
        with account_registry.locked(f.store, f.name):
            return _write_result(f, got)
    except account_registry.AccountLockTimeout:  # 取得の排他を持つ間は世代が変わらないので、排他の外で確かめて書く
        return _write_result(f, got)


def _write_result(f: _Fetch, got: claude_usage.Usage) -> claude_usage.Usage:
    if not _same_generation(f):
        return f.error("reregistered")
    if got.error is None:
        write_fetch(f.path, got, f.clock())
    else:
        _mark(f.path, now=f.clock(), error=got.error)
    return got


@contextmanager
def _refresh_lock(config_dir: Path) -> Iterator[bool]:
    """claude と同じ更新の排他（`.oauth_refresh.lock`）を待たずに取る。取り方は `account_dir.refresh_lock` のとおり。"""
    with account_dir.refresh_lock(config_dir) as got:
        yield got


def _refresh(
    target: FetchTarget, seen: str, gate: FetchGate, options: FetchOptions = FetchOptions()
) -> tuple[str, Optional[dict[str, Any]]]:
    """動いていないアカウントのトークンを 1 回更新する（I16）。取得の排他の中で、登録の排他の外から呼ぶ。

    返りは `(結果, claudeAiOauth)` で、`claudeAiOauth` は `ok`・`fresh` のときだけ。`seen` は取得が読んだアクセストークン。
    更新の排他と「更新の途中」の予約は、POST の往復と (3) の書き込みの間も持ち、最後に放す。
    """
    f = _Fetch(target, gate, options)
    with ExitStack() as held:
        begun = _refresh_begin(f, seen, held)
        if not isinstance(begun, _Begun):
            return begun

        def on_start() -> Optional[str]:
            # POST のヘッダーを書き始める直前の判定。真偽値を `on_start` の約束（止めるなら理由の文字列）へ変える
            if not f.gate.begin_write():
                return "skipped"
            held.callback(f.gate.end_write)  # 保存の後に（成功でも失敗でも）放す
            return None

        refresh_s = limits.seconds("relay.oauth-refresh")
        # 接続までと送り始めてからを別に縛る（決定 6 の段階 5。ラッパーの見回りも同じ。接続が遅くても応答を読む時間を残す）
        got, new = claude_usage.refresh_oauth(begun.oauth, f.clock(), refresh_s, f.transport, on_start)
        if got == "skipped":
            return REFRESH_HALTED, None  # POST を始めなかった。認証ファイルも保留も書かない
        return _refresh_end(f, begun, got, new)


def _refresh_begin(f: _Fetch, seen: str, held: ExitStack) -> Union[_Begun, tuple[str, Optional[dict[str, Any]]]]:
    """(1) 登録の排他の中で確かめ、予約と更新の排他を `held` に取る。POST へ進むなら `_Begun`、そうでなければ結果。"""
    try:
        with account_registry.locked(f.store, f.name, wait=f.gate.lock_wait(True)):
            return _refresh_check(f, seen, held)
    except account_registry.AccountLockTimeout:  # 排他を取れなければ更新せず、今の値で続ける
        return "skipped", None


def _refresh_check(f: _Fetch, seen: str, held: ExitStack) -> Union[_Begun, tuple[str, Optional[dict[str, Any]]]]:
    if not _same_generation(f):
        return "reregistered", None
    if account_dir.in_use(f.store, f.name):
        return "skipped", None  # 動いている claude が自分で更新する
    local = _ready(f)
    if local is HELD_PENDING:
        return REFRESH_HALTED, None
    if isinstance(local, str):
        return ("skipped" if local == "kept" else local), None
    if not f.gate.begin_refresh():
        return (REFRESH_HALTED if f.gate.bounded else "skipped"), None  # 停止・期限の後は更新を始めない
    held.callback(f.gate.end_refresh)
    if not held.enter_context(account_files.ndf_refreshing(f.store, f.name)):
        return "skipped", None  # マーカーの錠は取得の排他の中でだけ取るので、まず起きない
    if not held.enter_context(_refresh_lock(local.account)):
        return "skipped", None  # 残った排他を待たず、横取りしない
    return _refresh_reread(f, seen, local)


def _refresh_reread(f: _Fetch, seen: str, local: account_dir.Local) -> Union[_Begun, tuple[str, Optional[dict[str, Any]]]]:
    """予約と更新の排他を取った後に認証ファイルを読み直し、POST へ進むか決める。"""
    o = _oauth_in(account_dir.read_auth(local))
    if isinstance(o, str):
        return (NOT_LOCAL if o == NOT_LOCAL else "error"), None
    at = f.clock()
    if o.get("accessToken") != seen and _live(o, at):
        return "fresh", o  # 読み直した別の期限内のトークン
    if account_dir.refresh_dead(o, at):
        done = _relogin_gated(f)
        return done if done is not None else (REFRESH_HALTED, None)
    return _Begun(local, o)


def _relogin_gated(f: _Fetch) -> Optional[tuple[str, None]]:
    """`_revoked` を、期限のあるゲートでは `begin_write` を通したときだけ行う。拒まれれば書かずに None（決定 6 の (3)）。"""
    if not f.gate.bounded:
        return _revoked(f)
    if not f.gate.begin_write():
        return None
    try:
        return _revoked(f)
    finally:
        f.gate.end_write()


def _revoked(f: _Fetch) -> tuple[str, None]:
    """取り消し（`rejected`）を受けて `needs_relogin` を立てる。呼ぶ側が登録の排他を持ち、使用の届けが無いと確かめた後に呼ぶ。"""
    with suppress(account_registry.AccountError, OSError):  # noqa: NDF402 ファイル: 書けなくても取り消しは次の更新で受け直して立てる
        account_registry.mark_relogin(f.store, f.name)
    return "rejected", None


def _refresh_end(f: _Fetch, begun: _Begun, got: str, new: Optional[dict[str, Any]]) -> tuple[str, Optional[dict[str, Any]]]:
    """(3) 登録の排他を取り直し、POST に使った組が今の認証ファイルと同じときだけ応答を当てる。"""
    base = (begun.oauth.get("accessToken"), begun.oauth.get("refreshToken"))
    try:
        with account_registry.locked(f.store, f.name):
            return _refresh_apply(f, base, got, new)
    except account_registry.AccountLockTimeout:  # 排他の外で認証ファイルを置き換えず、成功は保留に書く
        if got == "ok" and new is not None:
            return _keep(begun.local, f, base, new)
        return "error", None  # `needs_relogin` は次の間隔の更新で取り消しを受け直して立てる


def _replaced(o: Any, at: float) -> tuple[str, Optional[dict[str, Any]]]:
    """POST の間に替わった認証ファイルのトークン。期限内なら `fresh`、そうでなければ `changed`（応答を当てない）。"""
    if isinstance(o, dict) and isinstance(o.get("accessToken"), str) and o["accessToken"] and _live(o, at):
        return "fresh", dict(o)
    return "changed", None


def _refresh_apply(f: _Fetch, base: tuple[Any, Any], got: str, new: Optional[dict[str, Any]]) -> tuple[str, Optional[dict[str, Any]]]:
    if not _same_generation(f):
        return "reregistered", None
    local = _local_of(f)
    if isinstance(local, str):
        return local, None
    auth = account_dir.read_auth(local)
    if isinstance(auth, str):
        return (NOT_LOCAL, None) if auth == NOT_LOCAL else ("changed", None)
    body, st = auth
    o = body.get("claudeAiOauth")
    if not isinstance(o, dict) or (o.get("accessToken"), o.get("refreshToken")) != base:
        return _replaced(o, f.clock())  # POST の間に利用者が別のログインで置き換えた
    if got == "rejected":
        if account_dir.in_use(f.store, f.name):
            return "rejected_in_use", None  # POST の間に子が起動した。その子の `/login` が通れば `needs_relogin` は要らない
        return _revoked(f)
    if got != "ok" or new is None:
        return "error", None
    if account_dir.replace_auth(local, st, new, body):
        return "ok", new
    return _reread(f, base, new)  # 書けなかったか、比べた後に誰かが書いた


def _keep(local: account_dir.Local, f: _Fetch, base: tuple[Any, Any], new: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
    """認証ファイルへ当てられなかった成功の応答を保留に書き、返ったトークンで続ける（次の確かめで `apply_pending` が当てる）。

    `write_pending` は `local` の実体の設定ディレクトリにだけ書く。保留も書けなければ `unsaved`。"""
    if account_dir.write_pending(local, f.generation, base, new):
        return "ok", new
    return _UNSAVED, None


def _reread(f: _Fetch, base: tuple[Any, Any], new: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
    """置き換えが偽のとき読み直す。POST に使った組が残れば書き込みの失敗（容量・I/O）として保留に書き、替わっていれば書いた側を残す。"""
    local = _local_of(f)
    if isinstance(local, str):
        return local, None
    auth = account_dir.read_auth(local)
    if isinstance(auth, str):
        return (NOT_LOCAL, None) if auth == NOT_LOCAL else ("changed", None)
    o = auth[0].get("claudeAiOauth")
    if isinstance(o, dict) and (o.get("accessToken"), o.get("refreshToken")) == base:
        return _keep(local, f, base, new)  # 更新先が旧い組を無効にしたかもしれないので、新しい組を捨てない
    return _replaced(o, f.clock())


class Busy(NamedTuple):
    """ラッパーの取得のスレッドが、排他を取れずに保留する取り直しの対象と頼んだ時刻（#5215 の決定 7）。"""

    target: FetchTarget
    since: float
