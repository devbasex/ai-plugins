"""`ndf relay account add <名前>`: OAuth のアカウントの登録（旧い `relay.py account add` を移した。#3569）。

結果 JSON を出すサブコマンドなので、登録は 2 回に分ける。1 回目（`--code` なし）は `claude auth login` を新しいセッションで
起動して生かしておき（待機中のログイン。標準入力は FIFO）、認可の URL と期限を返す。2 回目（`--code`）は認可コードの
1 行を FIFO へ書き、終了を待ち、`claude auth status` で本人を確かめ、同じメールアドレスと組織の重複が無ければ登録する。
認可コードは FIFO だけを通し、引数・環境変数・ファイル・結果へ書かない。

登録の途中の状態は旧いと同じ `<保存先>/.pending-<名前>/`（`config/`・`code.fifo`・`login.out`・`pending.json`）に置く。
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional, Union

import psutil

from ndf import identity
from ndf.adapters import claude as claude_adapter
from ndf.adapters import cli_floor, keychain
from ndf.contracts import facts, limits
from ndf.domains.relay import account_files, account_register
from ndf.domains.relay.account_register import COMMIT_FILE, LoginError, keychain_failure, require_absent  # noqa: F401
from ndf.domains.relay import account_registry as reg

PENDING_TTL = 600.0  # 登録の途中の状態の期限（秒。旧いと同じ）
POLL_INTERVAL = 0.1  # 締め切りまで条件を見直す間隔（秒）
PENDING_FIFO, PENDING_OUT, PENDING_FILE = "code.fifo", "login.out", "pending.json"
URL_RE = re.compile(r"https://[^\s\x07\x1b\"'<>]+")
# CSI（色など）と OSC（端末のリンク `ESC ] 8 ;; URL BEL 表示 ESC ] 8 ;; BEL` など）を落とす。OSC を残すとリンクの URL と表示の URL が BEL でつながって 1 本に読まれる
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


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
    # 子の環境の表の account-drop の行から引く。資格情報の保存先を上書きする変数（account-only-drop）も外し、claude が
    # `CLAUDE_CONFIG_DIR` だけから項目の名前を決めるようにする（共有の資格情報へ書かせない。#5138 の決定 7）
    drop = (
        *facts.ids("env", child="account-drop"),
        *facts.ids("env", child="account-only-drop"),
        "NDF_CLAUDE_ACCOUNT",
        identity.env_name("relay-dir"),
    )
    env = {k: v for k, v in environ.items() if k not in drop}
    env["CLAUDE_CONFIG_DIR"] = str(config_dir)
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
    for n in reg.names(store):
        if n == other_than:  # 登録し直す名前自身（壊れていても読まない）
            continue
        acc = reg.load(store, n)
        if acc is None or acc.email.lower() != email.lower():
            continue
        if not acc.org_id or not org_id or acc.org_id == org_id:
            return n
    return None


def check_name(store: Path, name: str) -> None:
    reg.check_name(name)
    if name in reg.key_names(store):
        raise LoginError("invalid", f"名前が登録済み API キーと重なる: {name}")
    try:
        old = reg.load(store, name)
    except reg.AccountError:
        if _broken_on_mac(store, name):
            return  # 確定が元の記録を退避し、捨てるときは元へ戻す（account_register._set_aside_broken・_restore_broken）
        raise
    if old is not None and not old.needs_relogin:
        raise LoginError("refused", f"登録済み: {name}。置き直すなら先に ndf relay account remove {name}")


def _broken_on_mac(store: Path, name: str) -> bool:
    """macOS で、読み込みに失敗した登録の `account.json` が、ファイルとしては読めるか（中身が壊れていると確かめられた）。

    受けるのは macOS だけである。macOS の確定は壊れた記録を途中のディレクトリへ退避し、確定を捨てるときは元へ戻すが、
    Linux の登録し直しは退避せずに消す。ファイルを読めない（一時的な失敗かもしれない）ときも受けない。"""
    if not account_files.keeps_in_keychain():
        return False
    try:
        (reg.account_dir(store, name) / reg.ACCOUNT_FILE).read_bytes()
    except OSError:  # noqa: NDF401 ファイル: 読めないのは壊れたと確かめられない（呼び手が元の失敗を投げる）
        return False
    return True


def _pending_config(store: Path, name: str) -> Path:
    """ログインの子へ渡す途中の設定ディレクトリ。Linux は従来どおり途中のディレクトリ（`pending_dir`）の下で、OS が辿る
    パスを作るディレクトリと同じにする（保存先の指定に symlink の直後の `..` があっても、字面の正規化で親が分かれない）。
    macOS は Keychain の項目の名前の元の文字列（`child_config_dir`。I17）。"""
    if account_files.keeps_in_keychain():
        return reg.child_config_dir(store, name, pending=True)
    return reg.pending_dir(store, name) / "config"


def _commit_path(store: Path, name: str) -> Path:
    return account_register.commit_path(store, name)


def _target(store: Path, name: str, environ: Mapping[str, str], pending: bool = False) -> account_files.Target:
    return account_files.Target(store, name, environ, pending)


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
        d = json.loads((reg.pending_dir(store, name) / PENDING_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない途中の状態は無いものとして作り直す
        return None
    ok = isinstance(d, dict) and isinstance(d.get("pid"), int) and isinstance(d.get("pid_start"), (int, float))
    return d if ok else None


def _alive(p: dict[str, Any]) -> bool:
    return _start_time(p["pid"]) == p["pid_start"]


def discard_pending(store: Path, name: str, environ: Optional[Mapping[str, str]] = None) -> None:
    """待機中のログインを止め（自分のセッションのグループへ SIGTERM → SIGKILL）、登録の途中の状態を消す。

    macOS は途中の項目を先に消し、消せたときだけディレクトリを消す（消せなければ `LoginError` でディレクトリを残す。I18）。
    途中の `config` か、ログインの子を起動した記録 `pending.json` が無ければ項目に触れない（`security` を打たない）。"""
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
    d = reg.pending_dir(store, name)
    if account_files.keeps_in_keychain() and (d / PENDING_FILE).is_file() and _pending_config(store, name).is_dir():
        got = account_files.item_delete(_target(store, name, os.environ if environ is None else environ, pending=True))
        # 保存先の拒否（文字列）も項目を消せていないので、ディレクトリを残す（保存先を直した後の打ち直しが同じ項目を消す）
        if isinstance(got, str) or got.kind != "ok":
            raise keychain_failure(got, name)
    reg.discard(d)


def _expired(store: Path, name: str, now: float) -> bool:
    p = _read_pending(store, name)
    if p and "expires" in p:
        return now >= float(p["expires"])
    try:
        return now - reg.pending_dir(store, name).stat().st_mtime > PENDING_TTL
    except FileNotFoundError:  # noqa: NDF401 ファイル: 消えた途中の状態は捨てるものが無い
        return False


def sweep_pending(store: Path, now: float, raise_for: Optional[str] = None) -> set[str]:
    """期限を過ぎた登録の途中の状態を捨て、捨てた名前を返す。

    捨てるのはその名前の登録の排他の中で期限を確かめ直してから。排他を持つ処理（認可コードを渡してログインの終わりを
    待っている `_finish` など）があれば待たずに見送る（ログインを止めず、登録の途中の資格情報を消さない）。
    `raise_for` の名前は、途中の項目を消せない失敗（`LoginError`）を呼び手へ投げる（その名前の登録が同じ削除を打ち直さない）。"""
    gone: set[str] = set()
    if not store.is_dir():
        return gone
    for e in store.iterdir():
        name = e.name.removeprefix(".pending-")
        if name != e.name and _expired(store, name, now) and _discard_expired(store, name, now, strict=name == raise_for):
            gone.add(name)
    return gone


def _commit_settled(store: Path, name: str) -> bool:
    """確定の後始末まで済んでいるか（本登録の `account.json` の世代が記録と同じで、前の世代の片付けの成功を記録が示す）。

    残るのは捨て損ねた途中のディレクトリだけである。世代が同じでも片付けが済んでいなければ、打ち直しが記録から片付け直すので残す。"""
    rec = account_register.read_commit(store, name)
    return (
        rec is not None
        and bool(rec.get(account_register.SETTLED))
        and account_register.current_generation(store, name) == rec["generation"]
    )


def _discard_settled(store: Path, name: str) -> bool:
    """後始末まで済んだ確定の、残った途中のディレクトリだけを消して真。Keychain の項目には触れない。消せなければ偽（見送る）。"""
    try:
        reg.discard(reg.pending_dir(store, name))
    except OSError:  # noqa: NDF401 ファイル: 消せない別の名前のディレクトリは見送り、指定された名前の登録を続ける
        return False
    return True


def _discard_expired(store: Path, name: str, now: float, strict: bool = False) -> bool:
    """その名前の登録の排他の中で期限を確かめ直し、過ぎていれば捨てて真。排他を持つ処理があれば待たずに偽。

    項目を消せなければ偽（`strict` なら、その `LoginError` を投げる）。

    確定の記録（`commit.json`）のあるディレクトリは、後始末まで済んだもの（`_commit_settled`）だけをディレクトリごと消し、Keychain の
    項目には触れない（途中の項目は確定が突き合わせて消し終えており、今その名前にある項目は NDF が作ったと確かめられない）。
    消せなければ見送る。後始末の済んでいない記録は、打ち直しが続けるので残す。登録する名前（`strict`）は、記録があれば
    打ち直しの続きが登録済みとして返すので捨てない。"""
    try:
        with reg.locked(store, name, wait=0):
            if not _expired(store, name, now):
                return False
            if _commit_path(store, name).exists():
                return not strict and _commit_settled(store, name) and _discard_settled(store, name)
            discard_pending(store, name)
            return True
    except reg.AccountLockTimeout:  # noqa: NDF401 ファイル: 処理中の登録は見送る
        return False
    except LoginError:
        if strict:
            raise  # 登録する名前の途中の状態。消せない理由を登録の失敗として返す
        return False  # 項目を消せない別の名前の途中の状態は見送る（その名前の登録が始めに打つ掃除で捨てる）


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
    """macOS は登録の排他を、前の途中の状態を捨てる前からログインの URL を読み終えるまで持つ（途中の項目を確かめて作るため）。"""
    hold = reg.locked(store, name) if account_files.keeps_in_keychain() else contextlib.nullcontext()
    with hold:
        return _start_held(store, name, environ, now)


def _start_held(store: Path, name: str, environ: Mapping[str, str], now: float) -> Added:
    claude = _claude()
    d, config = reg.pending_dir(store, name), _pending_config(store, name)
    env = auth_env(environ, config)
    require_claude(claude, env)  # 古ければ登録の途中の状態を作らずに止まる
    discard_pending(store, name, environ)
    reg.make_store(store)
    d.mkdir(mode=0o700)
    config.mkdir(mode=0o700)
    if account_files.keeps_in_keychain():
        try:
            require_absent(_target(store, name, environ, pending=True), name)  # 別のアカウントの項目と重ならない（I19）
        except LoginError:
            reg.discard(d)  # 今回作ったディレクトリだけ。見つかった項目には触れない
            raise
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
            discard_pending(store, name, environ)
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


# 登録の後始末（`account_register.register` の `settle`。前の世代・新しい世代を受け、登録の排他の中で呼ばれる。偽を返せば失敗）
Settle = account_register.Settle


def _register(store: Path, name: str, config_dir: Path, environ: Mapping[str, str], now: float, settle: Settle = None) -> Added:
    """呼ぶ側が登録の排他を持つ（`_finish` が認可コードを渡す前から持ち続ける）。"""
    body: Optional[dict[str, Any]] = None
    if account_files.keeps_in_keychain():
        body = _read_pending_item(store, name, config_dir, environ)
    ident = _identity(_claude(), config_dir, environ)
    if ident is None or (body is None and not (config_dir / reg.CRED_FILE).is_file()):
        raise LoginError("refused", "ログインが通らなかった。登録しない")
    owner = owner_of(store, ident.email, ident.org_id, other_than=name)
    if owner:
        raise LoginError("refused", f"同じメールアドレスと組織で登録済み: {owner}")
    if body is None:
        account_register.register_held(store, name, config_dir, ident, now, settle)
    else:
        account_register.register_mac(store, name, config_dir, ident, now, account_register.MacCommit(environ, body, settle))
    return Added(name, needs_code=False, email=ident.email, org_name=ident.org_name or None)  # noqa: NDF501 外部コマンド: 組織名の無い本人は null


def _parse_body(text: str) -> Optional[dict[str, Any]]:
    """途中の項目の中身。JSON のオブジェクトでなければ None（呼び手がログインが通らなかった・続きに使えないとみなす）。"""
    try:
        body = json.loads(text)
    except json.JSONDecodeError:  # noqa: NDF401 外部コマンド: Keychain の項目の中身が JSON でない
        return None
    return body if isinstance(body, dict) else None


def _read_pending_item(store: Path, name: str, config_dir: Path, environ: Mapping[str, str]) -> dict[str, Any]:
    """macOS: ログインした資格情報の入った途中の項目を読む。読めない・項目が無い・1 行に収まらないときは決定 8 の文で止まる。"""
    got = account_files.item_read(_target(store, name, environ, pending=True))
    if isinstance(got, str) or got.kind != "ok":
        raise keychain_failure(got, name, fallback=(config_dir / reg.CRED_FILE).is_file())
    body = _parse_body(got.value)
    if body is None:
        raise LoginError("refused", "ログインが通らなかった。登録しない")
    if not account_files.fits(_target(store, name, environ), body):
        raise keychain_failure(keychain.Result("too_long"), name)  # 確定を始めない
    return body


def _finish(store: Path, name: str, code: str, environ: Mapping[str, str], now: float, settle: Settle = None) -> Added:
    """使用中の確かめから登録を終えるまで登録の排他を持ち続ける（使用の届けは同じ排他の中で書くので、その間に使用が始まらない）。

    使用中なら認可コードを渡す前に止める（途中の状態を残し、子を終えた後に同じコードで打ち直せる）。"""
    with reg.locked(store, name):
        reg.refuse_in_use(store, name)
        return _pass_code(store, name, code, environ, now, settle)


def _pass_code(store: Path, name: str, code: str, environ: Mapping[str, str], now: float, settle: Settle) -> Added:
    p = _read_pending(store, name)
    try:
        if p is None:
            raise LoginError("precondition", f"登録の途中の状態が無いか期限切れ。先に ndf relay account add {name} を --code なしで打つ")
        code = code.strip()
        if not code or "\n" in code:
            raise LoginError("invalid", "認可コードが空か 2 行以上")
        try:
            fd = os.open(reg.pending_dir(store, name) / PENDING_FIFO, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as exc:
            raise LoginError("refused", f"待機中のログインが終わっていた。ndf relay account add {name} からやり直す") from exc
        try:
            os.write(fd, (code + "\n").encode())
        finally:
            os.close(fd)
        if not _wait_exit(p):
            raise LoginError("refused", "claude auth login が終わらなかった。登録しない")
        return _register(store, name, _pending_config(store, name), environ, now, settle)
    finally:
        # 確定の記録を書いた後の失敗は途中の状態を捨てない（打ち直しが記録の続きから確定を続ける）
        if not _commit_path(store, name).exists():
            _discard_after(store, name, environ)


def _discard_after(store: Path, name: str, environ: Mapping[str, str]) -> None:
    """失敗の後始末。失敗で抜けている間は、捨てられない失敗で元の失敗を隠さない（途中の状態は次の打ち直しが捨て直す）。"""
    if sys.exc_info()[0] is None:
        discard_pending(store, name, environ)
        return
    try:
        discard_pending(store, name, environ)
    except LoginError:  # noqa: S110 外部コマンド: 項目を消せない失敗。元の失敗を隠さず、次の打ち直しが捨て直す
        pass


def _continue_commit(store: Path, name: str, environ: Mapping[str, str], now: float, settle: Settle = None) -> Optional[Added]:
    """macOS: 確定の記録（`commit.json`）の続きから確定を続ける。新しいログインは始めない（I20）。

    記録の有無は登録の排他の中で見直す。排他を待つ間にほかの名前の登録の掃除が、後始末まで済んだ記録を消していれば、
    残っている登録から登録済みの結果を返す（登録が無いか登録し直しを待つ状態なら None。呼び手は記録の無い登録として続ける）。
    `account.json` まで置いた後なら後始末（前の世代の片付けと途中のディレクトリの削除）だけを続ける。それより前なら、
    確定を始めたときの登録が残っていること（世代が同じ）と、名前と本人がほかの登録と重ならないことを確かめ直してから続ける。
    外れれば確定を捨てて止まる（削除された登録を復活させない・重なる登録を確定しない）。"""
    with reg.locked(store, name):
        if not _commit_path(store, name).is_file():
            return _registered_result(store, name)
        rec = account_register.read_commit(store, name)
        if rec is None:  # 読めない記録は続きが分からない。途中の状態を捨てて 1 回目からやり直す
            discard_pending(store, name, environ)
            raise LoginError(
                "refused", f"確定の記録を読めなかったので、途中の登録を捨てた。ndf relay account add {name} の 1 回目からやり直す"
            )
        who = account_register.commit_identity(rec)
        added = Added(name, needs_code=False, email=who.email, org_name=who.org_name or None)  # noqa: NDF501 ファイル: 組織名の無い本人は null
        current = account_register.current_generation(store, name)
        if current == rec["generation"]:  # account.json まで置いた後。後始末だけが残っている
            account_register.finish_commit(store, name, rec, settle)
            return added
        reg.refuse_in_use(store, name)
        _recheck_commit(store, name, environ, rec, current)
        body, written = _resume_started(store, name, environ, rec) if rec["stage"] == "started" else (None, False)
        mac = account_register.MacCommit(environ, body, settle, rec, final_written=written)
        account_register.register_mac(store, name, _pending_config(store, name), who, now, mac)
        return added


def _registered_result(store: Path, name: str) -> Optional[Added]:
    """登録済みの結果（確定が済んだ登録）。登録が無いか、登録し直しを待つ（`needs_relogin`）か、読めなければ None。"""
    try:
        acc = reg.load(store, name)
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた登録は登録済みとして返さない（呼び手が記録の無い登録として確かめる）
        return None
    if acc is None or acc.needs_relogin:
        return None
    return Added(name, needs_code=False, email=acc.email, org_name=acc.org_name or None)  # noqa: NDF501 ファイル: 組織名の無い本人は null


def _start_over(name: str, why: str) -> LoginError:
    return LoginError("refused", f"{why}ので、途中の登録を捨てた。ndf relay account add {name} の 1 回目からやり直す")


def _recheck_commit(store: Path, name: str, environ: Mapping[str, str], rec: dict[str, Any], current: Optional[str]) -> None:
    """打ち直しの前に、1 回目の登録と同じ確かめをし直す。外れれば `LoginError`。

    まず、この環境の項目（`USER` から決まるアカウント名と、保存先のパスから決まるサービス名）が確定を始めたときと同じかを見る。
    違えば別の項目を扱うことになるので、何も消さずに記録を残して止まる。同じなら、確定を始めたときの登録の世代が今も同じか
    （壊れていた登録は、確定自身が `account.json` を途中のディレクトリへ移したときだけ、無い状態も同じとみなす）、
    名前が API キーと重ならないか、同じメールアドレスと組織の別の登録が無いかを見て、外れれば確定を捨てる。"""
    if account_register.commit_keys(store, name, environ) != rec["keychain"]:
        raise LoginError(
            "precondition",
            f"確定を始めたときと Keychain の項目の名前が違う（USER か保存先の指定が違う）。途中の登録はそのまま残した。"
            f"確定を始めたときと同じ USER と保存先で ndf relay account add {name} を打ち直す",
        )
    old = rec["old_generation"]
    if current != old and not (old == "" and current is None and account_register.set_aside_by_commit(store, name)):
        account_register.abandon(
            _target(store, name, environ), rec, _start_over(name, f"確定を止めている間に {name} の登録が外されたか置き換わった")
        )
    if name in reg.key_names(store):
        account_register.abandon(
            _target(store, name, environ), rec, LoginError("invalid", f"名前が登録済み API キーと重なる: {name}。途中の登録を捨てた")
        )
    who = account_register.commit_identity(rec)
    owner = owner_of(store, who.email, who.org_id, other_than=name)
    if owner:
        account_register.abandon(
            _target(store, name, environ), rec, LoginError("refused", f"同じメールアドレスと組織で登録済み: {owner}。途中の登録を捨てた")
        )


def _resume_started(store: Path, name: str, environ: Mapping[str, str], rec: dict[str, Any]) -> tuple[Optional[dict[str, Any]], bool]:
    """`stage=started` の打ち直しの続け方。(本登録の項目へ書く中身, 書き込みが済んでいるか)。

    途中の項目が無いか突き合わせられなくても、本登録の項目にこの確定の識別子が付いていれば書き終えているので続ける
    （書き終えた資格情報を捨てない）。付いていなければ書き込みは済んでいないので、途中の項目にも本登録の項目にも触れずに
    確定を捨てる（識別子の付いた項目が無いと確かめた後なので、識別子で絞った削除も打たない）。"""
    body, why = _resume_body(store, name, environ, rec)
    if why is None:
        return body, False
    if not account_register.final_written(_target(store, name, environ), rec):
        account_register.abandon(_target(store, name, environ), rec, why, final=False, pending=False)
    return None, True


def _resume_body(
    store: Path, name: str, environ: Mapping[str, str], rec: dict[str, Any]
) -> tuple[Optional[dict[str, Any]], Optional[LoginError]]:
    """`stage=started` の打ち直しで、本登録の項目へ書く中身を途中の項目から読み直す。(中身, None) か (None, 続けられない理由)。

    項目が無いか、中身が確定を始めたときに読んだもの（記録の `pending_digest`）と違えば続きに使えない。中身の違う項目は、
    止まっている間に置き換わったもので、この登録の資格情報と確かめられないので本登録へ書かない。読めなければ途中の項目も
    記録も消さずに決定 8 の文で止まる（ロックを解除して打ち直す）。"""
    got = account_files.item_read(_target(store, name, environ, pending=True))
    if account_files.item_missing(got):
        return None, _start_over(name, "途中の資格情報が無くなっていた")
    if isinstance(got, str) or got.kind != "ok":
        raise keychain_failure(got, name)
    body = _parse_body(got.value)
    if body is None or account_files.body_digest(body) != rec["pending_digest"]:
        return None, LoginError(
            "refused",
            "途中の資格情報がこの登録のものと確かめられないので、項目には触れずに途中の登録を捨てた。別の名前で ndf relay account add をやり直す",
        )
    return body, None


def add(
    store: Path, name: str, code: Optional[str], environ: Mapping[str, str], now: Optional[float] = None, settle: Settle = None
) -> Added:
    """`code` が無ければ待機中のログインを起動して認可コードを求め、あれば渡して登録する。

    `settle` は登録の排他の中で前の世代の記録を片付ける呼び出し（`account_register.register` の `settle`）。
    macOS で確定の記録（`commit.json`）が残っていれば、`code` によらず記録の続きから確定を続ける。
    """
    now = time.time() if now is None else now
    sweep_pending(store, now, raise_for=name)
    reg.check_name(name)
    if _commit_path(store, name).is_file():
        done = _continue_commit(store, name, environ, now, settle)
        if done is not None:
            return done
    check_name(store, name)
    if code is None:
        reg.ensure_free(store, name)  # 使用中の名前ではログインを始めない（認可を済ませた後に拒まない）
        return _start(store, name, environ, now)
    return _finish(store, name, code, environ, now, settle)


def logout(store: Path, name: str, environ: Mapping[str, str]) -> bool:
    """アカウントの設定ディレクトリで `claude auth logout` を打つ。通らなければ偽。"""
    claude = shutil.which(claude_adapter.CLAUDE)
    if claude is None:
        return False
    # 子へ渡す設定ディレクトリの文字列（I17）。macOS の Keychain の項目の名前はこの文字列から決まるので、削除の前に
    # 確かめた項目（`check_item`）と同じ文字列を渡す（保存先が相対パスでも、確かめた項目と別の項目を指さない）
    p = _auth(claude, reg.child_config_dir(store, name), environ, "logout")
    return p is not None and p.returncode == 0


def _own_mark(store: Path, name: str) -> Optional[str]:
    """今の登録の確定が本登録の項目へ付けた識別子（登録の世代）。識別子に使えない世代（旧い登録）や読めない登録は None。"""
    try:
        gen = reg.generation(store, name)
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた登録は世代が分からない（項目を識別子で絞れない）
        return None
    return gen if keychain.valid_mark(gen) else None


def _removal_failure(got: Union[keychain.Result, str], name: str) -> tuple[str, str]:
    err = keychain_failure(got, name, remove=True)
    return err.kind, str(err)


def check_item(store: Path, name: str, environ: Mapping[str, str]) -> Optional[tuple[str, str]]:
    """本登録の項目を消してよい対象か（I1。`security` は打たない）。拒めば (原因の種類, 文)。"""
    refused = account_files.check_target(_target(store, name, environ))
    return None if refused is None else _removal_failure(refused, name)


def purge_item(store: Path, name: str, environ: Mapping[str, str]) -> reg.Purged:
    """本登録の項目のうち、今の登録の確定が付けた識別子（登録の世代）を持つものだけを消す。

    削除はサービス名と識別子で検索して見つけた項目そのものを消す 1 回の `security` の起動で、上限の時間も 1 回分である
    （`keychain.delete` の `mark`）。削除の直前に利用者が同じ主キーの項目を作り直しても、識別子の無いその項目は消さない
    （自動で消すのは NDF が作ったものだけ。Value 6）。登録の世代が識別子に使えない（旧い登録・壊れた登録）ときは削除を打たない。
    識別子の項目を消せなかった（見つからない・旧い登録）ときだけ、主キーの項目が残るかをもう 1 回引く。残っていれば消さずに
    `Purged.left`（利用者への知らせ）を返し、呼び手は登録を外して知らせる（利用者に打ち直しを求めない。Value 1）。
    `security` が失敗すれば `Purged.blocked`（原因の種類, 文）で、呼び手は登録を外さずに止まる。

    2 回目の起動は、識別子の項目が見つからないときだけ増える。待つ上限は削除と合わせて 1 回分（`relay.keychain-prompt`）を
    共有する。採らなかった案: 引かずに「残っているかもしれない」と毎回知らせる（起動は増えないが、項目が無い普通の打ち直しでも
    確かめられない警告を出し、claude の更新で識別子が外れた資格情報が残っても、残ったかどうかを利用者が自分で調べることになる）。"""
    target = _target(store, name, environ)
    mark = _own_mark(store, name)
    spent = 0.0
    if mark is not None:
        got = account_files.item_delete(target, mark=mark)
        if isinstance(got, str) or got.kind != "ok":
            return reg.Purged(blocked=_removal_failure(got, name))
        if account_files.item_deleted(got):
            return reg.Purged()  # 主キーの項目は識別子の付いたこの項目だった（主キーは一意）
        spent = got.seconds
    left = account_files.item_present(target, spent)
    if account_files.item_missing(left):
        return reg.Purged()
    if isinstance(left, str) or left.kind != "ok":
        return reg.Purged(blocked=_removal_failure(left, name))
    key = account_files.item_key(target)
    return reg.Purged(
        left=f"Keychain に、この登録の確定が付けた識別子を持たない項目（アカウント名 {key['account']}・サービス名 {key['service']}）が"
        f"残っている。NDF が作ったと確かめられないので消していない（登録は外した）。不要なら、キーチェーンアクセスでアカウント名と"
        f"サービス名の両方が一致する項目を確かめて消す"
    )
