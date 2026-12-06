"""`ndf relay account add <名前>`: OAuth のアカウントの登録（旧い NDF の中継の複製の `account add` を移した。#3569）。

結果 JSON を出すサブコマンドなので、登録は 2 回に分ける。1 回目（`--code` なし）は `claude auth login` を新しいセッションで
起動して生かしておき（待機中のログイン。標準入力は FIFO）、認可の URL と期限を返す。2 回目（`--code`）は認可コードの
1 行を FIFO へ書き、終了を待ち、`claude auth status` で本人を確かめ、同じメールアドレスと組織の重複が無ければ登録する。
認可コードは FIFO だけを通し、引数・環境変数・ファイル・結果へ書かない。

登録の途中の状態は旧いと同じ `<保存先>/.pending-<名前>/`（`config/`・`code.fifo`・`login.out`・`pending.json`）に置く。
"""

from __future__ import annotations

import functools
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Optional

import psutil

from ndf import identity
from ndf.adapters import claude as claude_adapter
from ndf.adapters import cli_floor
from ndf.contracts import facts, limits
from ndf.domains.relay import account_dir, account_files, account_register, account_relogin
from ndf.domains.relay import account_registry as reg

PENDING_TTL = 600.0  # 登録の途中の状態の期限（秒。旧いと同じ）
POLL_INTERVAL = 0.1  # 締め切りまで条件を見直す間隔（秒）
PENDING_CONFIG, PENDING_FIFO, PENDING_OUT, PENDING_FILE = "config", "code.fifo", "login.out", "pending.json"
URL_RE = re.compile(r"https://[^\s\x07\x1b\"'<>]+")
# CSI（色など）と OSC（端末のリンク `ESC ] 8 ;; URL BEL 表示 ESC ] 8 ;; BEL` など）を落とす。OSC を残すとリンクの URL と表示の URL が BEL でつながって 1 本に読まれる
# 子の `claude auth login` がブラウザを開くコマンド（`BROWSER`）。何もしないコマンドにし、登録の経路を `--code` の 1 つにする。
# 開くと、localhost へ戻る認可で子が認可コードを待たずにログインを終え、登録されないまま残る（#5236）
NO_BROWSER = "/usr/bin/true"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


class LoginError(Exception):
    """登録できない。`kind` は結果の原因の種類（`refused`・`precondition`・`invalid`）。"""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


class Added(NamedTuple):
    """登録の結果。`needs_code` なら認可コードが要る（`url` と `expires_at` を持つ）。"""

    name: str
    needs_code: bool
    url: Optional[str] = None
    expires_at: Optional[str] = None
    email: Optional[str] = None
    org_name: Optional[str] = None


def _claude() -> str:
    """PATH から claude を探す。バージョンは確かめない（`require_claude` が起動と同じ環境で確かめる）。"""
    path = shutil.which(claude_adapter.CLAUDE)
    if path is None:
        raise LoginError("precondition", f"{claude_adapter.CLAUDE} が PATH に無い")
    return path


def require_claude(claude: str, env: Mapping[str, str]) -> None:
    """`claude` が下限より古ければ `LoginError("precondition")`（`cli_floor`。#3691）。

    `env` は認証のコマンドと同じ環境（`auth_env`）を渡す。`claude --version` にも、外している親の認証を渡さない。
    """
    cli_floor.refuse_old("claude", claude, functools.partial(LoginError, "precondition"), env)  # type: ignore[arg-type]


def auth_env(environ: Mapping[str, str], config_dir: Path) -> dict[str, str]:
    """専用の設定ディレクトリで claude を打つ環境（親の認証の変数を外し、`CLAUDE_CONFIG_DIR` を置く）。"""
    # 親の認証を子のログインへ持ち込まない。認証の値・提供元の選択・認証のプロファイルは、登録済みアカウントの子と同じく
    # 子の環境の表の account-drop の行から引く
    drop = (*facts.ids("env", child="account-drop"), "NDF_CLAUDE_ACCOUNT", identity.env_name("relay-dir"))
    env = {k: v for k, v in environ.items() if k not in drop}
    env["CLAUDE_CONFIG_DIR"] = str(config_dir)
    env["BROWSER"] = NO_BROWSER
    return env


def _auth(claude: str, config_dir: Path, environ: Mapping[str, str], *args: str) -> Optional[subprocess.CompletedProcess]:
    """`claude auth <args>` を打つ。起動できなければ None、claude が下限より古ければ `LoginError("precondition")`。"""
    env = auth_env(environ, config_dir)
    require_claude(claude, env)
    try:
        return subprocess.run(
            [claude, "auth", *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=limits.seconds("relay.claude-auth"),
        )
    except (OSError, subprocess.SubprocessError):  # noqa: NDF401 外部コマンド: 起動できなければ None（呼び手がログインの失敗として止める）
        return None


def _identity(claude: str, config_dir: Path, environ: Mapping[str, str]) -> Optional[reg.Identity]:
    """`claude auth status --json` のメールアドレス・組織の ID・組織名。ログインしていなければ None。"""
    p = _auth(claude, config_dir, environ, "status", "--json")
    if p is None:
        return None
    try:
        d = json.loads(p.stdout)
    except ValueError:  # noqa: NDF401 外部コマンド: JSON でない出力はログインしていないとみなす
        return None
    if not isinstance(d, dict) or not d.get("loggedIn") or not isinstance(d.get("email"), str):
        return None
    org_id, org_name = d.get("orgId"), d.get("orgName")
    return reg.Identity(d["email"], org_id if isinstance(org_id, str) else "", org_name if isinstance(org_name, str) else "")


def owner_of(store: Path, email: str, org_id: str, other_than: str) -> Optional[str]:
    """同じメールアドレスと組織で登録済みのアカウントの名前。どちらかの組織が分からなければ同じとみなす。"""
    who = reg.Identity(email, org_id, "")
    for n in reg.names(store):
        acc = reg.load(store, n)
        if n != other_than and acc is not None and reg.same_person(acc, who):
            return n
    return None


def check_name(store: Path, name: str) -> None:
    """登録できる名前の形か（登録の排他を取らずに確かめられるものだけ。登録済みかは `_admit` が排他の中で確かめる）。"""
    reg.check_name(name)
    if name in reg.key_names(store):
        raise LoginError("invalid", f"名前が登録済み API キーと重なる: {name}")
    if sys.platform == "darwin":
        raise LoginError("precondition", "macOS では登録できない（claude が資格情報を Keychain に置き、.credentials.json を書かない）")


_NOT_LOCAL_DIR = "のディレクトリが保存先の中の実体でない（symlink など）"


def _admit(store: Path, name: str, environ: Mapping[str, str], now: float) -> None:
    """登録の排他の中で、使用中でなく、登録済みなら登録し直せる形か（`account_relogin.relogin_block`）と本人を確かめられるか
    （`_known_person`）を、同じ排他の中で 1 回読んだ登録で確かめる。

    使用中なら `AccountInUse`。登録済みでも、再登録が要る（`needs_relogin`）かログインが切れた登録は通す（登録し直し）。"""
    reg.refuse_in_use(store, name)
    old = reg.load(store, name)
    if old is None:
        return
    why = account_relogin.relogin_block(store, old, account_dir.shared_config_file(environ), now)
    if why == account_relogin.BUSY:
        raise LoginError("refused", f"{name} のトークンの更新の途中。何も変えていない。少し待って打ち直す")
    if why == account_relogin.LEFTOVER:
        lock = shlex.quote(str(account_relogin.refresh_lock_path(store, name)))
        raise LoginError(
            "refused",
            f"{name} の更新の排他 {lock} が残っていて、オーナー（NDF か、同じ設定ディレクトリで動く Claude Code）を確かめられない。"
            f"何も変えていない。{name} を使う Claude Code と NDF（レーン・ラッパー・ndf relay account list などの使用率の取得）を"
            f"すべて止めてから rmdir {lock} で消し、打ち直す（止める前に消すと、取り直した別の更新と重なる）",
        )
    if why == account_relogin.NOT_LOCAL:
        raise LoginError("refused", _not_local_text(name, _NOT_LOCAL_DIR))
    if why is not None:
        raise LoginError(
            "refused",
            f"登録済み: {name}。置き直すなら先に ndf relay account remove {name}（アカウントのディレクトリを会話の履歴ごと消す）",
        )
    _known_person(store, old, environ)  # 本人を確かめられない登録は、ブラウザの認可の前に止める（コード側でも排他の中で確かめ直す）


def _not_local_text(name: str, why: str) -> str:
    return f"{name} のアカウント{why}。何も書いていない。ndf relay account list で {name} の状態を確かめ、直してから打ち直す"


def pending_dir(store: Path, name: str) -> Path:
    return store / f".pending-{name}"


def _start_time(pid: int) -> Optional[float]:
    try:
        p = psutil.Process(pid)
        if p.status() == psutil.STATUS_ZOMBIE:
            return None
        return round(p.create_time(), 2)
    except psutil.Error:  # noqa: NDF401 外部コマンド: 無いプロセスは開始の時刻を持たない
        return None


def _read_pending(store: Path, name: str) -> Optional[dict[str, Any]]:
    try:
        d = json.loads((pending_dir(store, name) / PENDING_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない途中の状態は無いものとして作り直す
        return None
    ok = isinstance(d, dict) and isinstance(d.get("pid"), int) and isinstance(d.get("pid_start"), (int, float))
    return d if ok else None


def _alive(p: dict[str, Any]) -> bool:
    return _start_time(p["pid"]) == p["pid_start"]


def waiting_until(store: Path, name: str, now: float) -> Optional[str]:
    """待機中のログインが生きていて期限内なら、その期限（ISO 8601）。無い・終わった・期限切れなら None（読むだけ）。"""
    p = _read_pending(store, name)
    if p is None or not _alive(p) or _expired(store, name, now):
        return None
    until = p.get("expires_at")
    return until if isinstance(until, str) else None


def discard_pending(store: Path, name: str) -> None:
    """待機中のログインを止め（自分のセッションのグループへ SIGTERM → SIGKILL）、登録の途中の状態を消す。"""
    p = _read_pending(store, name)
    if p is not None and _alive(p):
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p["pid"], sig)
            except OSError:
                break
            _wait_until(lambda: not _alive(p), limits.seconds("procs.stop-tree"))
            if not _alive(p):
                break
    reg.discard(pending_dir(store, name))


def _expired(store: Path, name: str, now: float) -> bool:
    p = _read_pending(store, name)
    if p and "expires" in p:
        return now >= float(p["expires"])
    try:
        return now - pending_dir(store, name).stat().st_mtime > PENDING_TTL
    except FileNotFoundError:  # noqa: NDF401 ファイル: 消えた途中の状態は捨てるものが無い
        return False


def sweep_pending(store: Path, now: float) -> set[str]:
    """期限を過ぎた登録の途中の状態を捨て、捨てた名前を返す。

    捨てるのはその名前の登録の排他の中で期限を確かめ直してから。排他を持つ処理（認可コードを渡してログインの終わりを
    待っている `_finish` など）があれば待たずに見送る（ログインを止めず、登録の途中の資格情報を消さない）。"""
    gone: set[str] = set()
    if not store.is_dir():
        return gone
    for e in store.iterdir():
        name = e.name.removeprefix(".pending-")
        if name != e.name and _expired(store, name, now) and _discard_expired(store, name, now):
            gone.add(name)
    return gone


def _discard_expired(store: Path, name: str, now: float) -> bool:
    """その名前の登録の排他の中で期限を確かめ直し、過ぎていれば捨てて真。排他を持つ処理があれば待たずに偽。"""
    try:
        with reg.locked(store, name, wait=0):
            if not _expired(store, name, now):
                return False
            discard_pending(store, name)
            return True
    except reg.AccountLockTimeout:  # noqa: NDF401 ファイル: 処理中の登録は見送る（次の登録が始めに打つ掃除で捨てる）
        return False


def _read_url(out: Path, proc: subprocess.Popen) -> Optional[str]:
    deadline = time.monotonic() + limits.seconds("relay.login-url")
    while time.monotonic() < deadline:
        try:
            text = ANSI_RE.sub("", out.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            text = ""
        urls = URL_RE.findall(text)
        if urls:
            return next((u for u in urls if "oauth" in u), urls[0])
        if proc.poll() is not None:
            return None
        time.sleep(POLL_INTERVAL)
    return None


def _start(store: Path, name: str, environ: Mapping[str, str], now: float) -> Added:
    claude = _claude()
    d = pending_dir(store, name)
    env = auth_env(environ, d / PENDING_CONFIG)
    require_claude(claude, env)  # 古ければ登録の途中の状態を作らずに止まる
    discard_pending(store, name)
    reg.make_store(store)
    d.mkdir(mode=0o700)
    (d / PENDING_CONFIG).mkdir(mode=0o700)
    os.mkfifo(d / PENDING_FIFO, 0o600)
    os.close(os.open(d / PENDING_OUT, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    ok = False
    try:
        rfd = os.open(d / PENDING_FIFO, os.O_RDWR)  # 読み手を先に持つ（2 回目の書き込みを待たせない）
        ofd = os.open(d / PENDING_OUT, os.O_WRONLY | os.O_APPEND)
        try:
            proc = subprocess.Popen([claude, "auth", "login"], env=env, stdin=rfd, stdout=ofd, stderr=ofd, start_new_session=True)
        except OSError as exc:
            raise LoginError("precondition", f"claude auth login を起動できない（{exc}）") from exc
        finally:
            os.close(rfd)
            os.close(ofd)
        expires = now + PENDING_TTL
        started = _start_time(proc.pid) or 0.0  # noqa: NDF501 外部コマンド: 開始の時刻を読めなければ 0（生きているとみなさない）
        row = {"version": 1, "name": name, "pid": proc.pid, "pid_start": started, "created_at": reg.iso_utc(now)}
        reg.write(d / PENDING_FILE, {**row, "expires_at": reg.iso_utc(expires), "expires": expires})
        url = _read_url(d / PENDING_OUT, proc)
        if url is None:
            raise LoginError("refused", "claude auth login が認可の URL を出さなかった")
        ok = True
    finally:
        if not ok:
            discard_pending(store, name)
    return Added(name, needs_code=True, url=url, expires_at=reg.iso_utc(expires))


def _wait_until(done: Callable[[], bool], seconds: float) -> bool:
    """締め切り（今から `seconds` 秒）まで `POLL_INTERVAL` ごとに `done` を見る。成り立てば真、締め切りを越えたら偽。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if done():
            return True
        time.sleep(POLL_INTERVAL)
    return False


def _wait_exit(p: dict[str, Any]) -> bool:
    return _wait_until(lambda: not _alive(p), limits.seconds("relay.login-exit"))


# 登録の後始末（`account_register.register` の `settle`。前の世代・新しい世代を受け、登録の排他の中で呼ばれる）
Settle = Optional[Callable[[Optional[str], str], None]]


class _Step(NamedTuple):
    """認可コードを渡す前に決めて、登録の確定まで引き継ぐもの。`admitted` は `_admit` が通した時点の保存先の実体
    （`account_dir.check_local`。ディレクトリが無い・symlink・確かめられなければ None）。"""

    settle: Settle = None
    admitted: Optional[account_dir.Local] = None


def _register(store: Path, name: str, config_dir: Path, environ: Mapping[str, str], now: float, step: _Step = _Step()) -> Added:
    """呼ぶ側が登録の排他を持つ（`_finish` が認可コードを渡す前から持ち続ける）。"""
    ident = _identity(_claude(), config_dir, environ)
    if ident is None or not (config_dir / reg.CRED_FILE).is_file():
        raise LoginError("refused", "ログインが通らなかった。登録しない")
    if not ident.org_id:  # 重複の判定と登録の両方に、補った組織の ID を使う
        ident = ident._replace(org_id=account_relogin.login_org(config_dir, ident.email))
    owner = owner_of(store, ident.email, ident.org_id, other_than=name)
    if owner:
        raise LoginError("refused", f"同じメールアドレスと組織で登録済み: {owner}")
    try:
        old = reg.load(store, name)
    except reg.AccountError:  # 壊れた登録は本人を比べられない。今までどおり置き換える（register_held が扱う）
        old = None
    if old is not None:
        _same_owner(store, old, ident, environ)
    with _replacing(store, name, old, environ, now, step.admitted):
        account_register.register_held(store, name, config_dir, ident, now, step.settle)
    return Added(name, needs_code=False, email=ident.email, org_name=ident.org_name or None)  # noqa: NDF501 外部コマンド: 組織名の無い本人は null


def _known_person(store: Path, old: reg.Account, environ: Mapping[str, str]) -> reg.Identity:
    """登録の本人（`account_relogin.registered_person`。分からない項目は空）。実体が外れた・設定ファイルを読めない・登録簿と
    設定ファイルの組織が違うなら止める。"""
    name = old.name
    prev = account_relogin.registered_person(store, old, account_dir.shared_config_file(environ))
    if isinstance(prev, reg.Identity):
        return prev
    why = {
        account_relogin.NOT_LOCAL: _NOT_LOCAL_DIR,
        account_relogin.UNREADABLE: "の設定ファイルを読めず、本人を確かめられない",
        account_relogin.ORG_MISMATCH: "の登録簿とアカウントの設定ファイルで組織が違い、本人を確かめられない",
    }[prev]
    raise LoginError("refused", _not_local_text(name, why))


def _same_owner(store: Path, old: reg.Account, ident: reg.Identity, environ: Mapping[str, str]) -> None:
    """登録し直しで、認可した本人が登録と同じかを確かめる（`account_relogin.same_owner`）。違うか確かめられなければ止める。

    登録し直しは同じ本人の認証の置き換えだけ。本人を替えるのは remove の後の add（明示の操作）に限る。"""
    name = old.name
    prev = _known_person(store, old, environ)
    if account_relogin.same_owner(prev, ident):
        return
    if not prev.email or prev.email.lower() == ident.email.lower():
        what = f"認可先の組織（{ident.org_id or '確かめられない'}）が {name} の登録の組織（{prev.org_id}）と同じと確かめられない"
    else:
        what = f"認可した本人（{ident.email}）が {name} の登録（{prev.email}）と違う"
    raise LoginError(
        "refused",
        f"{what}。登録を変えていない。同じ本人・組織で認可し直すか別の名前で add する。"
        f"{name} の本人を替えるなら ndf relay account remove {name}（アカウントのディレクトリを会話の履歴ごと消す）の後に add する",
    )


def _finish(store: Path, name: str, code: str, environ: Mapping[str, str], now: float, settle: Settle = None) -> Added:
    """使用中の確かめから登録を終えるまで登録の排他を持ち続ける（使用の届けは同じ排他の中で書くので、その間に使用が始まらない）。

    使用中なら認可コードを渡す前に止める（途中の状態を残し、子を終えた後に同じコードで打ち直せる）。"""
    with reg.locked(store, name):
        _admit(store, name, environ, now)
        return _pass_code(store, name, code, environ, now, _Step(settle, _admitted(store, name, environ)))


def _admitted(store: Path, name: str, environ: Mapping[str, str]) -> Optional[account_dir.Local]:
    """`_admit` が通した時点の保存先の実体（認可の前の認証ファイルと保留の実体）。置き換えの前の確かめ直しが比べる。"""
    final = reg.account_dir(store, name)
    if final.is_symlink() or not final.is_dir():
        return None
    local = account_dir.check_local(store, Path(os.path.abspath(final)), account_dir.shared_config_file(environ))
    return None if isinstance(local, str) else local


@contextmanager
def _replacing(
    store: Path, name: str, old: Optional[reg.Account], environ: Mapping[str, str], now: float, admitted: Optional[account_dir.Local]
) -> Iterator[None]:
    """登録し直しの置き換えの間だけ、Claude Code と共用の更新の排他を、確かめた保存先の実体の下で持つ（同じ設定ディレクトリの
    更新と置き換えが重ならない）。ログインの終わりの待ちと本人の確かめは含めない。新しく置く登録（ディレクトリが無いか symlink）は
    持たない（symlink は置き換えで外し、リンク先には触れない）。

    ログインの切れで登録し直す登録（`needs_relogin` が立っていない）は、排他を取った後に認証ファイルと保留を確かめ直し、待つ間に
    Claude Code がログインを戻していれば・保留の更新が増えていれば置き換えない（`_admit` の判定はコードを渡す前のもの）。"""
    final = reg.account_dir(store, name)
    if final.is_symlink() or not final.is_dir():
        yield
        return
    account, shared = Path(os.path.abspath(final)), account_dir.shared_config_file(environ)
    local = account_dir.check_local(store, account, shared)
    if isinstance(local, str):
        raise LoginError("refused", _not_local_text(name, _NOT_LOCAL_DIR))
    wait = account_files.refresh_post_max()
    with account_files.held_refresh_lock(local, wait) as why:
        if why == account_files.BUSY:
            raise LoginError(
                "refused",
                f"{name} のトークンの更新が {wait:g} 秒で終わらず、認証ファイルを置き換えられない。登録していない。"
                f"少し待って ndf relay account add {name} からやり直す",
            )
        if why == account_files.NOT_LOCAL:
            raise LoginError("refused", _not_local_text(name, _NOT_LOCAL_DIR))
        if why is not None:
            raise LoginError(
                "precondition",
                f"{name} の更新の排他を作れない（{why}）。登録していない。保存先の書き込みの権限と空き容量を確かめてから "
                f"ndf relay account add {name} からやり直す",
            )
        if old is not None and not old.needs_relogin and _relogin_moot(store, account, shared, admitted, old, now):
            raise LoginError(
                "refused",
                f"{name} のログインが登録し直しの途中で戻ったか（同じ設定ディレクトリの Claude Code の更新）、保留の更新が増えた。"
                f"登録し直していない。ndf relay account list で {name} の状態を確かめる",
            )
        yield


def _relogin_moot(store: Path, account: Path, shared: Path, admitted: Optional[account_dir.Local], old: reg.Account, now: float) -> bool:
    """更新の排他の中で取り直した認証ファイルと保留を、`_admit` が通した時点の実体（`admitted`）と比べ、置き換えを止めるか。

    止めるのは次のどれか。認可の前の実体が無い・ディレクトリを確かめ直せない・ディレクトリか保留が変わった。認証ファイルが変わって
    いて、確かめられない（読めない・差し替わった）か、使えるログインを持つ（Claude Code が戻した。`account_dir.login_usable`）か、
    保留が当てられて今の時刻で更新できる（`account_files.applicable_pending`）。認証ファイルが認可の前のまま（同じ実体か、無いまま）
    なら、`_admit` が登録し直しを通した状態が続いているので止めない（変わっていない同じトークンを回復とみなさない）。"""
    local = account_dir.check_local(store, account, shared)
    if admitted is None or isinstance(local, str) or local.ids.get("dir") != admitted.ids.get("dir"):
        return True  # 実体を確かめ直せなければ置き換えない
    if local.ids.get(reg.PENDING_FILE) != admitted.ids.get(reg.PENDING_FILE):
        return True
    if local.ids.get(reg.CRED_FILE) == admitted.ids.get(reg.CRED_FILE):
        return False
    auth = account_dir.read_auth(local)
    if isinstance(auth, str) or account_dir.login_usable(auth, now):
        return True
    pending = account_files.applicable_pending(old.generation, local)
    return pending is not None and not account_dir.refresh_dead(pending, now)


def _pass_code(store: Path, name: str, code: str, environ: Mapping[str, str], now: float, step: _Step) -> Added:
    p = _read_pending(store, name)
    try:
        if p is None:
            raise LoginError("precondition", f"登録の途中の状態が無いか期限切れ。先に ndf relay account add {name} を --code なしで打つ")
        code = code.strip()
        if not code or "\n" in code:
            raise LoginError("invalid", "認可コードが空か 2 行以上")
        try:
            fd = os.open(pending_dir(store, name) / PENDING_FIFO, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as exc:
            raise LoginError(
                "refused",
                f"待機中のログイン（claude auth login）が認可コードを受ける前に終わっていた（ブラウザの認可で終わったか、止められた）。"
                f"登録していない。ndf relay account add {name} を --code なしで打ち直し、出た URL で認可したコードを --code で渡す",
            ) from exc
        try:
            os.write(fd, (code + "\n").encode())
        finally:
            os.close(fd)
        if not _wait_exit(p):
            raise LoginError("refused", "claude auth login が終わらなかった。登録しない")
        return _register(store, name, pending_dir(store, name) / PENDING_CONFIG, environ, now, step)
    finally:
        discard_pending(store, name)


def add(
    store: Path, name: str, code: Optional[str], environ: Mapping[str, str], now: Optional[float] = None, settle: Settle = None
) -> Added:
    """`code` が無ければ待機中のログインを起動して認可コードを求め、あれば渡して登録する。

    呼ぶ側は同じ名前の取得の排他を持つ（`cli_account._fetching`）。登録し直しの判定は、その排他を更新の証拠にしない。

    `settle` は登録の排他の中で前の世代の記録を片付ける呼び出し（`account_register.register` の `settle`）。
    """
    now = time.time() if now is None else now
    sweep_pending(store, now)
    check_name(store, name)
    if code is None:
        with reg.locked(store, name):  # 使用中・登録し直せない名前ではログインを始めない（認可を済ませた後に拒まない）
            _admit(store, name, environ, now)
        return _start(store, name, environ, now)
    return _finish(store, name, code, environ, now, settle)


def logout(store: Path, name: str, environ: Mapping[str, str]) -> bool:
    """アカウントの設定ディレクトリで `claude auth logout` を打つ。通らなければ偽。"""
    claude = shutil.which(claude_adapter.CLAUDE)
    if claude is None:
        return False
    p = _auth(claude, reg.account_dir(store, name), environ, "logout")
    return p is not None and p.returncode == 0
