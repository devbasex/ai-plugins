"""ラッパーの判断の入力のキャッシュ: 使用率のキャッシュと、名前ごとの起動できるかのキャッシュ（#3604 #3864 の決定 3・5）。

使用率のキャッシュ（`UsageCache`）と起動できるかのキャッシュ（`LaunchCache`）を別々に持ち、別々に失効させる。
どちらも源のファイルの `stat`（`lstat` を含む）のスタンプで比べ、スタンプが同じなら源を開かない。
ラッパー（`wrapper.py`）から行数の上限のため分けた（判断の入力を読む責務）。
"""

from __future__ import annotations

import math
import os
import time
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, NamedTuple, Optional, Sequence

from ndf.adapters import cli_floor
from ndf.adapters.claude import CLAUDE
from ndf.contracts import limits
from ndf.domains.relay import account_choice, account_decide, account_dir, account_effective, account_files, accounts, session_env
from ndf.domains.relay import account_registry as reg

LSTAT = " (lstat)"  # `account_dir.ready` のスタンプのキーの末尾（その名前は lstat で比べる）
# macOS で候補の判定を並べるスレッドの上限。既定の Keychain のパスの取得は、この上限とは別に 1 本を使う
PROBE_WORKERS = 8


class UsageCache(NamedTuple):
    """取得の記録から読んだ使用率の行。`stamp` は読んだ源のスタンプ、`valid_until` は窓のリセット・外した間の終わりの最小。

    `spent` は使用率の API が上限の到達を返した名前（行と同じ取得の記録から取る）。`generations` は読んだ登録の世代（名前 → 世代）。
    """

    stamp: tuple
    valid_until: float
    rows: list[account_decide.Usage]
    spent: frozenset[str]
    generations: Mapping[str, str]


class LaunchCache(NamedTuple):
    """1 つの名前の判定のキャッシュ。`ready` が返した `Probe` のスタンプと理由（None は起動できる）。"""

    stamps: dict[str, Optional[tuple]]
    result: Optional[str]
    at: float = 0.0  # 判定のために読み始めた時刻（`time.monotonic()`。macOS の読み直しの比べに使う）
    end: Optional[float] = None  # 同じ読み取りで得たリフレッシュトークンの期限（`Probe.end`。macOS の再登録の判定に使う）


@dataclass
class Inputs:
    """判断の入力。`names` は再登録が要らず外した間でない登録済みアカウント（起動できるかを確かめる前の候補）。"""

    usage: Optional[UsageCache] = None
    launch: dict[str, LaunchCache] = field(default_factory=dict)
    names: tuple[str, ...] = ()
    # 候補を読んだ回の登録済みアカウントの名前（再登録が要るものも含む）と、使用率を取りにいく名前と世代。取得の対象は起動の候補と
    # 分け、再登録が要らなければ外した間の名前と起動の前の確かめに外れた名前も取る（受け入れ条件 7 は登録済みのアカウントの数だけ取る）
    registered: tuple[str, ...] = ()
    fetch: dict[str, str] = field(default_factory=dict)
    # 従量の接続の替え先の判定（名前 → キャッシュ。`account_choice.fallbacks` の `Probe`）と、この続きで認証に失敗した接続先
    fallback: dict[str, LaunchCache] = field(default_factory=dict)
    tried: frozenset[str] = frozenset()

    def candidates(self) -> list[str]:
        """起動できる候補（`names` のうちキャッシュの理由が None のもの）。"""
        return [n for n in self.names if n in self.launch and self.launch[n].result is None]

    def fallbacks(self) -> list[str]:
        """起動できる従量の接続（キャッシュの理由が None で `tried` に無いもの。`metered` の順）。"""
        return [n for n, c in self.fallback.items() if c.result is None and n not in self.tried]

    def excluded(self, name: str, rows: Optional[Sequence[account_decide.Usage]] = None) -> Optional[str]:
        """試す前に外す理由の符号（候補に無ければキャッシュの理由か `unusable`、上限なら `limited`）。外さなければ None。

        `rows` を渡せば、上限をその行（今回の取得の結果。#5215）で判定し、行に無い名前は上限として外さない。

        従量の接続は、設定が無いか検証に外れれば `metered_unavailable`、`tried` にあれば `tried`（上限の観測は当てない）。
        """
        if name == reg.METERED:
            cached = self.fallback.get(name)
            if cached is None:
                return "metered_unavailable"
            return cached.result or ("tried" if name in self.tried else None)
        if name not in self.candidates():
            cached = self.launch.get(name)
            return cached.result if cached is not None and cached.result else "unusable"
        if rows is None:
            rows = self.usage.rows if self.usage is not None else []
        return "limited" if any(u.name == name and u.limited for u in rows) else None


def _stat(key: str) -> Optional[tuple]:
    lstat = key.endswith(LSTAT)
    return account_effective.stat_stamp(key[: -len(LSTAT)] if lstat else key, lstat)  # 作る側と同じ形で比べる


def _recheck_due(old: LaunchCache) -> bool:
    """macOS で、判定を作ってから `relay.keychain-recheck` を過ぎたか（成功も `keychain_unavailable` も同じ。Linux は常に偽）。"""
    return account_files.keeps_in_keychain() and time.monotonic() - old.at >= limits.seconds(account_files.RECHECK_LIMIT)


def _to_probe(store: Path, accs: Mapping[str, reg.Account], held: Mapping[str, float]) -> dict[str, reg.Account]:
    """macOS で起動の確かめに掛ける登録。再登録の記録（`needs_relogin`）が立っていない登録で、期限も同じ読み取りから得る。

    外した間（`held`）の登録のうち、保留のファイルがあるものは除く。保留があれば期限は判定しない（`account_dir.refresh_until`
    と同じ）ので、期限のために読む必要が無く、外した間は起動の先にもならないからである。外した間が終われば、次の見回りで確かめる。"""
    return {n: a for n, a in accs.items() if not a.needs_relogin and not (n in held and os.path.lexists(store / n / reg.PENDING_FILE))}


def _judged(accs: dict[str, reg.Account], probed: Mapping[str, LaunchCache], now: float) -> dict[str, reg.Account]:
    """macOS の再登録の判定。期限は起動の確かめのキャッシュ（`LaunchCache.end`）から取り、項目を読み直さない。"""
    return account_choice.relogin_judged(accs, {n: c.end for n, c in probed.items() if n in accs}, now)


def _still_valid(old: Optional[LaunchCache]) -> bool:
    """前の判定を読み直さずに使えるか（スタンプが同じで、macOS の読み直しの時期でない）。

    既定の Keychain のパスが引ける前に作った判定は、パスが引けた後も `relay.keychain-recheck` を過ぎるまで使う。
    パスのスタンプは次の判定から入る（設計書の「macOS の起動の前の確かめのスタンプ」）。すぐ読み直すと、変わっていない候補ごとに
    `security` を 1 回余分に起動する。"""
    return old is not None and unchanged(old.stamps) and not _recheck_due(old)


def stamp(path: Path) -> Optional[tuple]:
    """1 つのファイルのスタンプ（無ければ None）。"""
    return _stat(str(path))


def unchanged(stamps: Mapping[str, Optional[tuple]]) -> bool:
    """キャッシュのスタンプがどれも今の `stat` と同じか（源のファイルを開かない）。"""
    return all(_stat(k) == v for k, v in stamps.items())


def _usage_sources(state_dir: Path, store: Path, generations: Mapping[str, str]) -> list[Path]:
    return [accounts.held_path(state_dir), *(accounts.fetch_path(store, n, g) for n, g in sorted(generations.items()))]


def _usage(state_dir: Path, store: Path, now: float, generations: Mapping[str, str], stamp: tuple) -> UsageCache:
    """使用率を読み直す。`valid_until` は過ぎていない窓のリセット・外した間の終わりの最小。"""
    ends = [r for n, g in generations.items() for _, r in accounts.windows_of(store, n, g).values() if r > now]
    ends += list(accounts.held(state_dir, now, generations).values())
    rows, spent = accounts.usage_rows(store, now, generations)
    return UsageCache(stamp, min(ends, default=math.inf), rows, spent, dict(generations))


class Reader:
    """1 本のラッパーの判断の入力のキャッシュ。`environ` は親の環境、`cwd`・`argv` は子の作業ディレクトリと起動引数。"""

    # 候補の判定を並べる executor を作る関数（テストが待たない偽物へ差し替える）
    executor: Callable[..., Executor] = ThreadPoolExecutor

    def __init__(self, store: Path, state_dir: Path, environ: Mapping[str, str], cwd: Path, argv: Sequence[str]):
        self.store, self.state_dir, self.environ, self.cwd, self.argv = store, state_dir, environ, cwd, list(argv)
        self.inputs = Inputs()
        self.tried: set[str] = set()  # この続きで認証に失敗した接続先（ラッパーの `Wrapper.tried` と同じ集合）
        self._accs: Optional[tuple[tuple, dict[str, reg.Account]]] = None  # 登録簿のスタンプと読んだ登録
        # 登録簿と認証ファイルのスタンプと、名前ごとのリフレッシュトークンで更新できる最後の時刻（トークンそのものは覚えない）。
        # Linux だけが使う（macOS は起動の確かめのキャッシュの `LaunchCache.end` を使う）
        self._ends: Optional[tuple[tuple, dict[str, Optional[float]]]] = None
        self._held: Optional[tuple[tuple, dict[str, float]]] = None  # 外した間の記録のスタンプと世代と、終わりの時刻
        self._now = -math.inf  # 最後に候補を読んだ時刻（`recheck` が外した間の終わりと比べる）
        # 従量の接続の設定のスタンプ（保存した設定の `metered.json`。環境変数の設定は起動の間に変わらないので空）と、そのときの判定と、
        # 判定のときに `claude` を解決した `PATH` と実パスの組（未検出は None。関所のバージョンに依る候補が無く解決しなければ空）と、
        # そのときの子の基本の `PATH`（設定が `PATH` を持たない従量の接続の子の `PATH`）
        self._fallback: Optional[
            tuple[dict[str, Optional[tuple]], dict[str, LaunchCache], dict[Optional[str], Optional[str]], Optional[str]]
        ] = None
        # 子の `PATH` をそろえる起動先の NDF の根（ラッパーの `launched_root`。替え先の判定を実際の子と同じ `PATH` で打つ）
        self.launched_root: Optional[Path] = None

    def child_environ(self) -> Mapping[str, str]:
        """替え先の判定に使う親の環境。起動先の根が分かれば、実際の子と同じく `PATH` を `with_launched_ndf` でそろえる。"""
        return self.environ if self.launched_root is None else session_env.with_launched_ndf(self.environ, self.launched_root)

    def _loaded(self) -> dict[str, reg.Account]:
        """登録済みアカウント。登録簿のディレクトリ・各登録のディレクトリと `account.json` のスタンプが同じなら読み直さない。"""
        stamp = self._registry_stamp()
        if self._accs is None or self._accs[0] != stamp:
            self._accs = (stamp, account_choice.loaded(self.store))
        return self._accs[1]

    def registered(self, now: float) -> dict[str, reg.Account]:
        """再登録の判定を `now` で当てた登録済みアカウント。起動の知らせ（`launch_target.start_notes`）が候補の作成と同じ判定を
        使う（知らせのためだけに資格情報を読み直さない）。macOS では起動の確かめを打ってキャッシュに残し、続く候補の作成が使い回す。"""
        loaded = self._loaded()
        if not account_files.keeps_in_keychain():
            return self._registered(loaded, now)
        held = self._held_until({n: a.generation for n, a in loaded.items()}, now)
        self.inputs.launch = self._start_probes(_to_probe(self.store, loaded, held))()
        return _judged(loaded, self.inputs.launch, now)

    def login_ends(self, now: float) -> dict[str, Optional[float]]:
        """再登録が必要でない登録済みアカウントのログインの期限（秒。読めなければ None）。`registered` の判定が読んだ値を返し、読み直さない。"""
        self.registered(now)
        if account_files.keeps_in_keychain():
            return {n: cached.end for n, cached in self.inputs.launch.items()}
        return dict(self._ends[1]) if self._ends is not None else {}

    def _registered(self, accs: dict[str, reg.Account], now: float) -> dict[str, reg.Account]:
        """Linux: `accs`（同じ見回りの `_loaded`）に、再登録が要るか（リフレッシュトークンの期限）を `now` で当てる（#5215）。

        期限は登録簿と認証ファイルのスタンプが同じなら読み直さない。判定は、ファイルが同じでも呼ぶたびに `now` で行う。
        認証ファイルの `stat` は候補を読むときだけ打ち、使用率だけを読む見回りでは打たない。保留のファイルの出し入れは
        各登録のディレクトリのスタンプ（`_accs` のキー）が変わるので読み直す。macOS は `_judged` を使う。
        """
        key = (self._accs[0] if self._accs is not None else None, tuple(_stat(str(self.store / n / reg.CRED_FILE)) for n in accs))
        if self._ends is None or self._ends[0] != key:
            self._ends = (key, account_choice.refresh_ends(self.store, accs, self.environ))
        return account_choice.relogin_judged(accs, self._ends[1], now)

    def _registry_stamp(self) -> tuple:
        base = _stat(str(self.store))
        if base is None or not os.path.isdir(self.store):
            return (base,)
        with os.scandir(self.store) as it:
            entries = sorted(e.name for e in it if reg.valid_name(e.name))
        dirs = tuple((e, _stat(str(self.store / e)), _stat(str(self.store / e / reg.ACCOUNT_FILE))) for e in entries)
        return (base, dirs)

    def _held_until(self, generations: Mapping[str, str], now: float) -> dict[str, float]:
        """外した間（名前 → 終わり）。記録のスタンプと世代が同じなら読み直さず、終わりの過ぎた名前だけを落とす。"""
        key = (_stat(str(accounts.held_path(self.state_dir))), tuple(sorted(generations.items())))
        if self._held is None or self._held[0] != key:
            self._held = (key, accounts.held(self.state_dir, -math.inf, generations))
        return {n: until for n, until in self._held[1].items() if until > now}

    def recheck(self, name: str) -> Optional[str]:
        """1 つの名前へ `ready` を打ち直してキャッシュを置き換え、理由の符号（起動できれば None）を返す（子を止める直前の確かめ）。

        別のラッパーがその名前を外していれば（認証の失敗など）、`unusable` を返す。外した記録は `ready` の前と後の 2 回見る。
        前は、外れた名前のために `security` を打たないため。後は、macOS で `ready` が Keychain を読む間に外された名前を通さないため。"""
        loaded = self._loaded()
        acc = loaded.get(name)
        if acc is None:
            return "unusable"
        generations = {n: a.generation for n, a in loaded.items()}
        if name in self._held_until(generations, self._now):
            return "unusable"  # 候補を読んだ後に、別のラッパーが外した
        got = self._probe(acc, None)
        self.inputs.launch[name] = got
        if got.result is None and name in self._held_until(generations, self._now):
            return "unusable"  # 確かめの間に、別のラッパーが外した
        return got.result

    def recheck_fallback(self, name: str) -> Optional[str]:
        """従量の接続の替え先の判定を、設定のスタンプが変わっていれば打ち直してキャッシュを置き換え、外す理由の符号
        （起動できれば None）を返す（子を止める直前の確かめ）。"""
        self.inputs.fallback = self._fallbacks(self.inputs.fallback)
        return self.inputs.excluded(name)

    def read(self, now: float, need_candidates: bool) -> Inputs:
        """使用率のキャッシュはスタンプが同じで `now < valid_until` なら使い、違えば使用率だけを読み直す（`ready` を打たない）。

        登録と外した間はスタンプが変わったときだけ読み直し、同じ見回りの登録を候補の判定と取得の対象（`Inputs.fetch`）にも使う。
        再登録が要るかの判定（認証ファイルの期限）と起動できるかのキャッシュは、`need_candidates` が真のときだけ行い、
        起動できるかは名前ごとにスタンプを比べ、変わった名前にだけ `ready` を打ち直す。

        macOS では、再登録の記録が無い登録の全員を先に起動の確かめに掛け、期限もその読み取りから得る（`_judged`）。Keychain の
        項目を、期限のためと起動できるかのために 2 回読まない。外した間の名前と期限の過ぎた名前の判定もキャッシュに残すが、
        候補（`Inputs.names`）に入らないので起動の先には選ばれない。
        """
        loaded = self._loaded()
        generations = {n: a.generation for n, a in loaded.items()}
        stamp = tuple((str(p), _stat(str(p))) for p in _usage_sources(self.state_dir, self.store, generations))
        old = self.inputs.usage
        if old is None or old.stamp != stamp or now >= old.valid_until:
            self.inputs.usage = _usage(self.state_dir, self.store, now, generations, stamp)
        if need_candidates:
            self._read_candidates(loaded, generations, now)
        return self.inputs

    def _read_candidates(self, loaded: dict[str, reg.Account], generations: Mapping[str, str], now: float) -> None:
        """候補・使用率の取得の対象・起動できるかのキャッシュを読み直す（`read` の `need_candidates`）。"""
        probed: Optional[dict[str, LaunchCache]] = None
        # 外した間は見回りの初めに読み、確かめに掛ける名前と候補の名前を決める（途中で `account use` が外した間を
        # 解いても、確かめていない名前を候補に入れない。解いた分は次の見回りで確かめる）
        held = self._held_until(generations, now)
        if account_files.keeps_in_keychain():
            launch = self._start_probes(_to_probe(self.store, loaded, held))
            self.inputs.fallback = self._fallbacks(self.inputs.fallback)
            probed = launch()
            accs = _judged(loaded, probed, now)
        else:
            accs = self._registered(loaded, now)
        usable = {n: a for n, a in accs.items() if not a.needs_relogin and n not in held}
        self.inputs.registered = tuple(accs)
        self.inputs.fetch = {n: a.generation for n, a in accs.items() if not a.needs_relogin}
        if probed is None:
            launch = self._start_probes(usable)
            self.inputs.fallback = self._fallbacks(self.inputs.fallback)
            probed = launch()
        # 確かめの間に別のラッパーが外した名前は、候補から外す（足すことはしない。解かれた名前は次の見回りで確かめる）
        latest = self._held_until(generations, now)
        self.inputs.names = tuple(n for n in usable if n not in latest)
        self.inputs.launch = probed
        self.inputs.tried = frozenset(self.tried)
        self._now = now

    def _fallbacks(self, old: dict[str, LaunchCache]) -> dict[str, LaunchCache]:
        """従量の接続の判定。設定・記録のスタンプが同じなら打ち直さない（`tried` は判定の後に `Inputs` が当てる）。
        登録簿の API キーは候補にしない（API クレジットは `claude -p` にしか使えず、対話の会話は必ず断られる。#6230）。

        設定が無い・壊れている（判定が空）ときも結果を残し、保存した設定のスタンプが変わったときだけ読み直す。保存した設定と
        候補の依存先を 1 つの表にまとめて持ち、同じファイル（`metered.json` など）は見回りごとに 1 回だけ `stat` する。
        子の環境（`child_environ`）は判定し直すときか `claude` を解決するときだけ作る。
        `metered.json` のスタンプは設定を読む前に 1 回だけ取り、候補の判定へも渡す。表では読む前のスタンプを残す（読んだ後に別の
        プロセスが更新したら、次の見回りでスタンプが違って読み直す。読んだ後のスタンプで上書きすると古い設定の判定が残る）。
        """
        cached = self._fallback
        envs: list[Mapping[str, str]] = []  # 子の環境（`PATH` の各要素のリンクをたどるので、要るときに 1 回だけ作る）
        resolved: dict[Optional[str], Optional[str]] = {}  # この判定で解決した `PATH` → `claude` の実パス（`PATH` ごとに 1 回だけ）

        def environ_of() -> Mapping[str, str]:
            if not envs:
                envs.append(self.child_environ())
            return envs[0]

        def exe_for(env: Mapping[str, str]) -> Optional[str]:
            key = env.get("PATH")
            if key not in resolved:
                resolved[key] = cli_floor.resolve(CLAUDE, {} if key is None else {"PATH": key}, self.cwd)
            return resolved[key]

        # 関所の働くバージョンかは `claude` の指す実行ファイルで決まる。シンボリックリンクの付け替えや `PATH` の変化で別の実行ファイルを
        # 指したら（未検出からの変化も含め）、旧ファイルのスタンプが同じでも判定し直す。前の判定が解いた `PATH` ごとに解き直し、子の
        # `PATH` が変われば（起動先の NDF の根の変化）判定し直す。関所に依る候補が無ければ `PATH` を探さない
        if cached is not None and cached[1] is old and unchanged(cached[0]) and self._same_exes(cached[2], cached[3], environ_of):
            return old
        read = account_choice.read_before(self.store, registry=False)._replace(exe_for=exe_for)
        # 環境変数の設定なら保存した設定に依らない。保存した設定は、判定が空でも依存先に入れる（後から設定したら読み直す）
        base = {} if reg.declared_env(self.environ) is not None else dict(read.stamps)
        decl = account_choice.metered_decl(self.store, self.environ)
        metered = decl if isinstance(decl, tuple) else None
        probes = account_choice.fallbacks(read, environ_of(), metered, self.cwd, self.argv, frozenset())
        got = {p.name: LaunchCache(p.stamps, p.reason) for p in probes}
        for p in probes:
            base.update({k: v for k, v in p.stamps.items() if k not in base})
        self._fallback = (base, got, resolved, environ_of().get("PATH") if resolved else None)
        return got

    def _same_exes(
        self, exes: dict[Optional[str], Optional[str]], base: Optional[str], environ_of: Callable[[], Mapping[str, str]]
    ) -> bool:
        """前の判定が解いた `PATH` ごとの `claude` の実パスが今も同じで、子の基本の `PATH` が前と同じか（解いていなければ真）。"""
        if not exes:
            return True
        same = all(cli_floor.resolve(CLAUDE, {} if p is None else {"PATH": p}, self.cwd) == e for p, e in exes.items())
        return same and environ_of().get("PATH") == base

    def _start_probes(self, usable: Mapping[str, reg.Account]) -> Callable[[], dict[str, LaunchCache]]:
        """候補の判定を始め、結果を受け取る関数を返す。前の判定を使える候補は打たない。

        macOS は Keychain の項目の読み取りが 1 件で最大 `relay.keychain` 秒止まりうるので、読み直す候補をスレッドで並べる
        （上限 `PROBE_WORKERS`）。上限以下の候補なら、判定がそろうまでの待ちは 1 回分で済む。上限を超える候補は上限ごとに待ちが増える。
        既定の Keychain のパスを引く時期なら、上限とは別の 1 本を足してその取得を先に投入し、結果は待たない。判定はパスを待たず、引けるまでは
        スタンプが空で、`relay.keychain-recheck` の時刻だけで読み直す。パスは候補のスタンプにだけ使うので、候補が無ければ引かない。
        引いている途中は投入し直さない。パスの取得が無く読み直す候補が 1 つ以下ならスレッドを作らない。Linux はファイルを読むだけなので順に打つ。

        スタンプに使うパスは、取得を投入する前に 1 回だけ読み、全候補へ同じ値を渡す。取得が候補の判定より先に終わっても、
        この見回りの判定はそのパスを使わない（どの候補がパスのスタンプを持つかが、スレッドの実行順で変わらない）。"""
        old = self.inputs.launch
        known = account_dir.known_keychain_file()
        kept = {n: c for n in usable if _still_valid(c := old.get(n))}
        due = {n: a for n, a in usable.items() if n not in kept}
        look_up = bool(usable) and account_dir.claim_keychain_lookup()
        if not look_up and (len(due) < 2 or not account_files.keeps_in_keychain()):
            got = {**kept, **{n: self._probe(a, None, known) for n, a in due.items()}}
            return lambda: {n: got[n] for n in usable}
        pool = self.executor(max_workers=min(len(due), PROBE_WORKERS) + look_up, thread_name_prefix="ndf-relay-probe")
        if look_up:
            pool.submit(account_dir.look_up_keychain_path)  # 結果は次の判定のスタンプで使う。ここでは待たない
        jobs: dict[str, Future] = {n: pool.submit(self._probe, a, None, known) for n, a in due.items()}
        pool.shutdown(wait=False)  # 打った判定は最後まで走らせ、受け取りは呼び手が `result` で待つ
        return lambda: {n: kept[n] if n in kept else jobs[n].result() for n in usable}

    def _probe(
        self, acc: reg.Account, old: Optional[LaunchCache], keychain_file: account_dir.KeychainFile = account_dir.NOW_KNOWN
    ) -> LaunchCache:
        if old is not None and _still_valid(old):
            return old
        # 読み直しの期限は読み始めから数える。打ち切りを待つ間にロックが解除されても、復帰の遅れを
        # `relay.keychain-recheck` に収める（読み終わりから数えると、待った分だけ延びる）
        started = time.monotonic()
        child = session_env.child_env(self.environ, self.state_dir, None, decided=True)
        launch = account_choice.launch_of(child, self.store, self.state_dir, acc, self.cwd, self.argv)
        got = account_dir.ready(self.store, acc.name, self.environ, launch, keychain_file)
        return LaunchCache(got.stamps, got.reason, started, got.end)
