"""`ndf relay account add <名前>`: OAuth のアカウントの登録（#3569）。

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
import shlex
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Optional, Union

import tenacity

from ndf import identity, process_start
from ndf.adapters import claude as claude_adapter
from ndf.adapters import cli_floor, keychain
from ndf.contracts import facts, limits
from ndf.domains.relay import account_dir, account_files, account_register, account_relogin, shared_lock
from ndf.domains.relay.account_register import COMMIT_FILE, LoginError, keychain_failure, require_absent  # noqa: F401
from ndf.domains.relay import account_registry as reg

PENDING_TTL = 600.0  # 登録の途中の状態の期限（秒。旧いと同じ）
POLL_INTERVAL = 0.1  # 締め切りまで条件を見直す間隔（秒）
PENDING_FIFO, PENDING_OUT, PENDING_FILE = "code.fifo", "login.out", "pending.json"
URL_RE = re.compile(r"https://[^\s\x07\x1b\"'<>]+")
# CSI（色など）と OSC（端末のリンク `ESC ] 8 ;; URL BEL 表示 ESC ] 8 ;; BEL` など）を落とす。OSC を残すとリンクの URL と表示の URL が BEL でつながって 1 本に読まれる
# 子の `claude auth login` がブラウザを開くコマンド（`BROWSER`）。何もしないコマンドにし、登録の経路を `--code` の 1 つにする。
# 開くと、localhost へ戻る認可で子が認可コードを待たずにログインを終え、登録されないまま残る（#5236）
NO_BROWSER = "/usr/bin/true"
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


class Added(NamedTuple):
    """登録の結果。`needs_code` なら認可コードが必要（`url` と `expires_at` を持つ）。"""

    name: str
    needs_code: bool
    url: Optional[str] = None
    expires_at: Optional[str] = None
    email: Optional[str] = None
    org_name: Optional[str] = None

    @classmethod
    def done(cls, name: str, email: Optional[str], org_name: Optional[str]) -> "Added":
        """登録を終えた結果（認可コードは不要）。組織名の無い本人は `org_name` を None にそろえる。"""
        return cls(name, needs_code=False, email=email, org_name=org_name or None)  # noqa: NDF501 外部コマンド: 組織名の無い本人は null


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
        if n == other_than:  # 登録し直す名前自身（壊れていても読まない）
            continue
        acc = reg.load(store, n)
        if acc is not None and reg.same_person(acc, who):
            return n
    return None


def check_name(store: Path, name: str) -> None:
    """登録できる名前の形か（登録の排他を取らずに確かめられるものだけ。登録済みかは `_admit` が排他の中で確かめる）。"""
    reg.check_name(name)
    if name in reg.key_names(store):
        raise LoginError("invalid", f"名前が登録済み API キーと重なる: {name}")


_NOT_LOCAL_DIR = "のディレクトリが保存先の中の実体でない（symlink など）"


def _admit(store: Path, name: str, environ: Mapping[str, str], now: float, baseline: bool = False) -> Optional[str]:
    """登録の排他の中で、使用中でなく、登録済みなら登録し直せる形か（`account_relogin.relogin_admission`）と本人を確かめられるか
    （`_known_person`）を、同じ排他の中で 1 回読んだ登録で確かめる。

    使用中なら `AccountInUse`。登録済みでも、再登録が必要（`needs_relogin`）かログインが切れた登録は通す（登録し直し）。
    macOS で中身の壊れた登録は通す（確定が元の記録を退避し、捨てるときは元へ戻す。`account_register._set_aside_broken`・`_restore_broken`）。

    返りは、macOS で `needs_relogin` の立っていない登録を通したときの本登録の項目の状態（`_Admitted.item`）。置き換えの前の
    確かめ直し（`_relogin_moot`）が比べる元である。ログインの切れで通したときは、通す判断に読んだ値をそのまま使う。
    確かめられない保留（`stuck`）で通したときは、判断に項目を読まないので、`baseline` が真のとき（認可コードを渡す `_finish`）
    だけここで 1 回読む。認可の URL を出す 1 回目は返りを使わないので読まない（`security` を増やさない）。ほかは None。"""
    reg.refuse_in_use(store, name)
    try:
        old = reg.load(store, name)
    except reg.AccountError:
        if _broken_on_mac(store, name):
            return None
        raise
    if old is None:
        return None
    admission = account_relogin.relogin_admission(store, old, environ, now)
    _refuse_locked(store, name, admission.why)
    if admission.why == account_relogin.NOT_LOCAL:
        raise LoginError("refused", _not_local_text(name, _NOT_LOCAL_DIR))
    if admission.why is not None:
        days = limits.seconds("relay.login-notice") / 86400
        raise LoginError(
            "refused",
            f"登録済み: {name}。ログインの期限（ndf relay account list に出る）の {days:g} 日前からは、"
            f"このまま登録し直せる。今すぐ置き直すなら先に ndf relay account remove {name}（アカウントのディレクトリを会話の履歴ごと消す）",
        )
    _known_person(store, old, environ)  # 本人を確かめられない登録は、ブラウザの認可の前に止める（コード側でも排他の中で確かめ直す）
    if old.needs_relogin or not _target(store, name, environ).in_keychain:
        return None
    return _item_state(admission.auth) if admission.auth is not None else _baseline_item(store, name, environ, baseline)


def _admit_renewal(store: Path, name: str, environ: Mapping[str, str], now: float) -> bool:
    """期限の近いログインの登録し直し（資格情報だけの差し替え。`_swap_login`）を通すか（#6586）。登録の排他の中で呼ぶ。

    使用中でも通す。更新の排他が残っている・本人を確かめられないときは、ほかの登録し直しと同じく認可の前に止める。"""
    if not account_relogin.renewable(store, name, environ, now):
        return False
    old = reg.load(store, name)
    assert old is not None  # `renewable` が同じ排他の中で読めた
    _refuse_locked(store, name, account_relogin.lock_block(store, name, reg.account_dir(store, name)))
    _known_person(store, old, environ)
    return True


def _refuse_locked(store: Path, name: str, why: Optional[str]) -> None:
    """トークンの更新の排他が残っている理由（`BUSY`・`LEFTOVER`）なら止める。ほかの理由では何もしない。"""
    if why == account_relogin.BUSY:
        raise LoginError("refused", f"{name} のトークンの更新の途中。何も変えていない。少し待って実行し直す")
    if why == account_relogin.LEFTOVER:
        lock = shlex.quote(str(account_relogin.refresh_lock_path(store, name)))
        raise LoginError(
            "refused",
            f"{name} の更新の排他 {lock} が残っていて、オーナー（NDF か、同じ設定ディレクトリで動く Claude Code）を確かめられない。"
            f"何も変えていない。{name} を使う Claude Code と NDF（レーン・ラッパー・ndf relay account list などの使用率の取得）を"
            f"すべて止めてから rmdir {lock} で消し、実行し直す（止める前に消すと、取り直した別の更新と重なる）",
        )


def _baseline_item(store: Path, name: str, environ: Mapping[str, str], baseline: bool) -> Optional[str]:
    """確かめられない保留で通した登録の、比べる元の項目の状態。`baseline` が偽（1 回目）なら読まずに None。"""
    if not baseline:
        return None
    local = account_dir.check_local(store, Path(os.path.abspath(reg.account_dir(store, name))), account_dir.shared_config_file(environ))
    return None if isinstance(local, str) else _item_state(account_dir.read_auth(local, _target(store, name, environ)))


def _not_local_text(name: str, why: str) -> str:
    return f"{name} のアカウント{why}。何も書いていない。ndf relay account list で {name} の状態を確かめ、直してから実行し直す"


def _broken_on_mac(store: Path, name: str) -> bool:
    """macOS で、読み込みに失敗した登録の `account.json` が、ファイルとしては読めるか（中身が壊れていると確かめられた）。

    受けるのは macOS だけである。macOS の確定は壊れた記録を途中のディレクトリへ退避し、確定を捨てるときは元へ戻すが、
    Linux の登録し直しは退避せずに消す。ファイルを読めない（一時的な失敗かもしれない）ときも受けない。"""
    if not account_files.in_keychain(reg.account_dir(store, name)):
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


def _read_pending(store: Path, name: str) -> Optional[dict[str, Any]]:
    try:
        d = json.loads((reg.pending_dir(store, name) / PENDING_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない途中の状態は無いものとして作り直す
        return None
    ok = isinstance(d, dict) and isinstance(d.get("pid"), int) and isinstance(d.get("pid_start"), (str, int, float))
    return d if ok else None


def _alive(p: dict[str, Any]) -> Optional[bool]:
    """待機中のログインが動いているか。確かめられなければ None。"""
    return process_start.still_running(p["pid"], p["pid_start"])


def waiting_until(store: Path, name: str, now: float) -> Optional[str]:
    """待機中のログインが生きていて期限内なら、その期限（ISO 8601）。無い・終わった・期限切れなら None（読むだけ）。"""
    p = _read_pending(store, name)
    if p is None or _alive(p) is False or _expired(store, name, now):
        return None
    until = p.get("expires_at")
    return until if isinstance(until, str) else None


def discard_pending(store: Path, name: str, environ: Optional[Mapping[str, str]] = None) -> None:
    """待機中のログインを止め（自分のセッションのグループへ SIGTERM → SIGKILL）、登録の途中の状態を消す。

    macOS は途中の項目を先に消し、消せたときだけディレクトリを消す（消せなければ `LoginError` でディレクトリを残す。I18）。
    途中の `config` か、ログインの子を起動した記録 `pending.json` が無ければ項目に触れない（`security` を打たない）。"""
    p = _read_pending(store, name)
    if p is not None and _alive(p) is True:  # 確かめられないときは、pid を使い回した別のプロセスを止めないよう送らない
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p["pid"], sig)
            except OSError:
                break
            _wait_until(lambda: _alive(p) is not True, limits.seconds("procs.stop-tree"))
            if _alive(p) is not True:
                break
    d = reg.pending_dir(store, name)
    if account_files.keeps_in_keychain() and (d / PENDING_FILE).is_file() and _pending_config(store, name).is_dir():
        got = account_files.item_delete(_target(store, name, os.environ if environ is None else environ, pending=True))
        # 保存先の拒否（文字列）も項目を消せていないので、ディレクトリを残す（保存先を直した後の実行し直しが同じ項目を消す）
        account_register.require_ok(got, name)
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
    `raise_for` の名前は、途中の項目を消せない失敗（`LoginError`）を呼び手へ投げる（その名前の登録が同じ削除を実行し直さない）。"""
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

    残るのは捨て損ねた途中のディレクトリだけである。世代が同じでも片付けが済んでいなければ、実行し直しが記録から片付け直すので残す。"""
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
    消せなければ見送る。後始末の済んでいない記録は、実行し直しが続けるので残す。登録する名前（`strict`）は、記録があれば
    実行し直しの続きが登録済みとして返すので捨てない。"""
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

    def read() -> tuple[bool, Optional[str]]:
        """（待ち終えたか, URL）。締め切りを過ぎた・URL が出た・ログインのプロセスが終わったら待ち終える。"""
        if time.monotonic() >= deadline:
            return True, None
        try:
            text = ANSI_RE.sub("", out.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            text = ""
        urls = URL_RE.findall(text)
        if urls:
            return True, next((u for u in urls if "oauth" in u), urls[0])
        return proc.poll() is not None, None

    retrying = tenacity.Retrying(
        retry=tenacity.retry_if_result(lambda got: not got[0]), wait=tenacity.wait_fixed(POLL_INTERVAL), sleep=time.sleep
    )
    return retrying(read)[1]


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
        started = process_start.recorded_start(proc.pid) or 0.0  # noqa: NDF501 外部コマンド: 開始の時刻を読めなければ 0（生きているとみなさない）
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
    return _wait_until(lambda: _alive(p) is False, limits.seconds("relay.login-exit"))


# 登録の後始末（`account_register.register` の `settle`。前の世代・新しい世代を受け、登録の排他の中で呼ばれる。偽を返せば失敗）
Settle = account_register.Settle


class _Admitted(NamedTuple):
    """`_admit` が通した時点の保存先。`local` は実体（`account_dir.check_local`）。`item` は macOS の本登録の項目の状態で、
    読めた中身の `account_files.body_digest` か、項目が無い・壊れている（`no_credentials`）。Linux と、読めなかった
    （`keychain_unavailable` など）ときは None（比べる材料が無い）。"""

    local: account_dir.Local
    item: Optional[str] = None


class _Step(NamedTuple):
    """認可コードを渡す前に決めて、登録の確定まで引き継ぐもの。`admitted` は `_admit` が通した時点の保存先
    （ディレクトリが無い・symlink・確かめられなければ None）。`renew` は期限の近いログインの資格情報だけを差し替えること。"""

    settle: Settle = None
    admitted: Optional[_Admitted] = None
    renew: bool = False


def _register(store: Path, name: str, config_dir: Path, environ: Mapping[str, str], now: float, step: _Step = _Step()) -> Added:
    """呼ぶ側が登録の排他を持つ（`_finish` が認可コードを渡す前から持ち続ける）。"""
    body: Optional[dict[str, Any]] = None
    if account_files.keeps_in_keychain():
        body = _read_pending_item(store, name, config_dir, environ)
    in_file = body is not None and shared_lock.in_file(reg.account_dir(store, name))
    ident = _logged_in(store, name, config_dir, environ, has_item=body is not None)
    try:
        old = reg.load(store, name)
    except reg.AccountError:  # 壊れた登録は本人を比べられない。今までどおり置き換える（register_held が扱う）
        old = None
    if old is not None:
        _same_owner(store, old, ident, environ)
        if step.renew:
            _swap_login(store, name, body if body is not None else _read_login_file(config_dir), environ, now)
            return Added.done(name, ident.email, ident.org_name)
    with _replacing(store, name, old, environ, now, step.admitted):
        if in_file:  # ファイルに置くアカウントの登録し直し。ログインの項目をファイルへ移し、Linux と同じ形で置く（#6146）
            reg.write(config_dir / reg.CRED_FILE, body)
            account_register.require_ok(account_files.item_delete(_target(store, name, environ, pending=True)), name)
        if body is None or in_file:
            account_register.register_held(store, name, config_dir, ident, now, step.settle)
        else:
            mac = account_register.MacCommit(environ, body, step.settle)
            account_register.register_mac(store, name, config_dir, ident, now, mac)
    return Added.done(name, ident.email, ident.org_name)


def _read_login_file(config_dir: Path) -> Optional[dict[str, Any]]:
    """途中の設定ディレクトリの認証ファイルの中身（`_logged_in` が有ることを確かめた後に読む）。壊れていれば None。"""
    return account_files.parse_body((config_dir / reg.CRED_FILE).read_text(encoding="utf-8"))


def _swap_login(store: Path, name: str, body: Optional[dict[str, Any]], environ: Mapping[str, str], now: float) -> None:
    """新しいログイン `body` の `claudeAiOauth` だけを、今の資格情報へ当てる（#6586）。

    登録の世代・設定ファイル・MCP サーバーの認証（資格情報のほかの項目）は変えない。世代を変えると、動いている会話が起動する
    `claude -p` が `reregistered` で断られるためである。動いている claude の更新とは、共用の更新の排他で重ならない。"""
    oauth = None if body is None else body.get("claudeAiOauth")
    if not isinstance(oauth, dict):
        raise LoginError("refused", "ログインが通らなかった。登録しない")
    # 前の登録を渡さない: 認可を待つ間に claude がトークンを更新していても、同じ本人の新しいログインで置き換えてよい
    with _replacing(store, name, None, environ, now, None):
        account = Path(os.path.abspath(reg.account_dir(store, name)))
        local, target = account_dir.check_local(store, account, account_dir.shared_config_file(environ)), _target(store, name, environ)
        auth = local if isinstance(local, str) else account_dir.read_auth(local, target)
        done = not isinstance(local, str) and not isinstance(auth, str)
        if not (done and account_dir.replace_auth(local, target, auth[1], oauth, auth[0])):
            raise LoginError(
                "refused", f"{name} の資格情報を書けなかった。今のログインは残っている。ndf relay account add {name} からやり直す"
            )


def _logged_in(store: Path, name: str, config_dir: Path, environ: Mapping[str, str], has_item: bool) -> reg.Identity:
    """ログインした本人（組織の ID を補ったもの）。ログインしていない・資格情報が無い・同じ本人が別名で登録済みなら止める。"""
    ident = _identity(_claude(), config_dir, environ)
    if ident is None:
        raise _code_rejected(name)
    if not has_item and not (config_dir / reg.CRED_FILE).is_file():
        raise LoginError("refused", "ログインが通らなかった。登録しない")
    if not ident.org_id:  # 重複の判定と登録の両方に、補った組織の ID を使う
        ident = ident._replace(org_id=account_relogin.login_org(config_dir, ident.email))
    owner = owner_of(store, ident.email, ident.org_id, other_than=name)
    if owner:
        raise LoginError("refused", f"同じメールアドレスと組織で登録済み: {owner}")
    return ident


def _code_rejected(name: str) -> LoginError:
    """認可コードが通らず `claude auth login` がログインしないまま終わった（#6224）。コードの値は文に入れない。"""
    return LoginError(
        "refused",
        f"認可コードが通らなかった（claude auth login がログインしないまま終わった）。登録していない。"
        f"ndf relay account add {name} を --code なしで実行し直し、新しい URL で認可したコードの全体を --code で渡す"
        f"（貼るときに前後へ余分な文字を入れない）",
    )


def _read_pending_item(store: Path, name: str, config_dir: Path, environ: Mapping[str, str]) -> dict[str, Any]:
    """macOS: ログインした資格情報の入った途中の項目を読む。読めない・項目が無い・1 行に収まらないときは決定 8 の文で止まる。"""
    got = account_files.item_read(_target(store, name, environ, pending=True))
    if account_register.keychain_failed(got):
        fallback = (config_dir / reg.CRED_FILE).is_file()
        # claude が Keychain に書けず予備のファイルへ逃がしたときだけ、原因がロックかを確かめる（#5331 の決定 3）
        if fallback and account_files.item_missing(got):
            locked = account_files.keychain_locked()
            if locked is not None:
                raise keychain_failure(keychain.Result("locked"), name, keychain_file=locked)
        # 項目も予備のファイルも無く、claude がログインしていなければ、認可コードが通らずに終わった（#6224）
        if not fallback and account_files.item_missing(got) and _identity(_claude(), config_dir, environ) is None:
            raise _code_rejected(name)
        raise keychain_failure(got, name, fallback=fallback)
    body = account_files.parse_body(got.value)
    if body is None:
        raise LoginError("refused", "ログインが通らなかった。登録しない")
    if not account_files.fits(_target(store, name, environ), body):
        raise keychain_failure(keychain.Result("too_long"), name)  # 確定を始めない
    return body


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

    使用中なら認可コードを渡す前に止める（途中の状態を残し、子を終えた後に同じコードで実行し直せる）。"""
    with reg.locked(store, name):
        if _admit_renewal(store, name, environ, now):
            return _pass_code(store, name, code, environ, now, _Step(renew=True))
        item = _admit(store, name, environ, now, baseline=True)
        return _pass_code(store, name, code, environ, now, _Step(settle, _admitted(store, name, environ, item)))


def _admitted(store: Path, name: str, environ: Mapping[str, str], item: Optional[str]) -> Optional[_Admitted]:
    """`_admit` が通した時点の保存先（認可の前の認証ファイルと保留の実体と、`_admit` が返した macOS の本登録の項目の状態 `item`）。
    置き換えの前の確かめ直し（`_relogin_moot`）が比べる。項目はここで読み直さない。"""
    final = reg.account_dir(store, name)
    if final.is_symlink() or not final.is_dir():
        return None
    local = account_dir.check_local(store, Path(os.path.abspath(final)), account_dir.shared_config_file(environ))
    return None if isinstance(local, str) else _Admitted(local, item)


def _item_state(auth: Union[tuple[dict[str, Any], Any], str]) -> Optional[str]:
    """本登録の項目の状態（`_Admitted.item`）。読めた中身の digest か `no_credentials`。読めなかったときは None。"""
    if isinstance(auth, str):
        return auth if auth == "no_credentials" else None
    return account_files.body_digest(auth[0])


@contextmanager
def _replacing(
    store: Path, name: str, old: Optional[reg.Account], environ: Mapping[str, str], now: float, admitted: Optional[_Admitted]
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
        target = _target(store, name, environ)
        if old is not None and not old.needs_relogin and _relogin_moot(store, (account, shared), admitted, old, now, target):
            raise LoginError(
                "refused",
                f"{name} のログインが登録し直しの途中で戻ったか（同じ設定ディレクトリの Claude Code の更新）、保留の更新が増えた。"
                f"登録し直していない。ndf relay account list で {name} の状態を確かめる",
            )
        yield


def _relogin_moot(
    store: Path,
    where: tuple[Path, Path],
    admitted: Optional[_Admitted],
    old: reg.Account,
    now: float,
    target: account_files.Target,
) -> bool:
    """更新の排他の中で取り直した認証ファイルと保留を、`_admit` が通した時点の実体（`admitted`）と比べ、置き換えを止めるか。

    止めるのは次のどれか。認可の前の実体が無い・ディレクトリを確かめ直せない・ディレクトリか保留が変わった。認証ファイルが変わって
    いて、確かめられない（読めない・差し替わった）か、使えるログインを持つ（Claude Code が戻した。`account_dir.login_usable`）か、
    保留が当てられて今の時刻で更新できる（`account_files.applicable_pending`）。認証ファイルが認可の前のまま（同じ実体か、無いまま）
    なら、`_admit` が登録し直しを通した状態が続いているので止めない（変わっていない同じトークンを回復とみなさない）。
    `where` は (アカウントの設定ディレクトリ, 共有の設定ファイル)、`target` は資格情報の保存先の対象。macOS は資格情報が Keychain の
    項目にあり認証ファイルの実体で変化を見られないので、項目を読み直し、`_admit` の時点の項目の状態（`admitted.item`）と比べる。
    同じ中身の項目か、項目が無いままなら、認証ファイルが認可の前のままの Linux と同じく止めない（確かめられない保留を
    登録し直しで `backups/` へ移す経路を、有効なトークンの項目や項目の無さを理由に塞がない）。"""
    local = account_dir.check_local(store, *where)
    if admitted is None or isinstance(local, str) or local.ids.get("dir") != admitted.local.ids.get("dir"):
        return True  # 実体を確かめ直せなければ置き換えない
    if local.ids.get(reg.PENDING_FILE) != admitted.local.ids.get(reg.PENDING_FILE):
        return True
    if not target.in_keychain and local.ids.get(reg.CRED_FILE) == admitted.local.ids.get(reg.CRED_FILE):
        return False
    auth = account_dir.read_auth(local, target)
    if target.in_keychain and admitted.item is not None and _item_state(auth) == admitted.item:
        return False
    if isinstance(auth, str) or account_dir.login_usable(auth, now):
        return True
    pending = account_files.applicable_pending(old.generation, local, target)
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
            fd = os.open(reg.pending_dir(store, name) / PENDING_FIFO, os.O_WRONLY | os.O_NONBLOCK)
        except OSError as exc:
            raise LoginError(
                "refused",
                f"待機中のログイン（claude auth login）が認可コードを受ける前に終わっていた（ブラウザの認可で終わったか、止められた）。"
                f"登録していない。ndf relay account add {name} を --code なしで実行し直し、出た URL で認可したコードを --code で渡す",
            ) from exc
        try:
            os.write(fd, (code + "\n").encode())
        finally:
            os.close(fd)
        if not _wait_exit(p):
            raise LoginError("refused", "claude auth login が終わらなかった。登録しない")
        return _register(store, name, _pending_config(store, name), environ, now, step)
    finally:
        # 確定の記録を書いた後の失敗は途中の状態を捨てない（実行し直しが記録の続きから確定を続ける）
        if not _commit_path(store, name).exists():
            _discard_after(store, name, environ)


def _discard_after(store: Path, name: str, environ: Mapping[str, str]) -> None:
    """失敗の後始末。失敗で抜けている間は、捨てられない失敗で元の失敗を隠さない（途中の状態は次の実行し直しが捨て直す）。"""
    if sys.exc_info()[0] is None:
        discard_pending(store, name, environ)
        return
    try:
        discard_pending(store, name, environ)
    except LoginError:  # noqa: S110 外部コマンド: 項目を消せない失敗。元の失敗を隠さず、次の実行し直しが捨て直す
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
        added = Added.done(name, who.email, who.org_name)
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
    return Added.done(name, acc.email, acc.org_name)


def _start_over(name: str, why: str) -> LoginError:
    return LoginError("refused", f"{why}ので、途中の登録を捨てた。ndf relay account add {name} の 1 回目からやり直す")


def _recheck_commit(store: Path, name: str, environ: Mapping[str, str], rec: dict[str, Any], current: Optional[str]) -> None:
    """実行し直しの前に、1 回目の登録と同じ確かめをし直す。外れれば `LoginError`。

    まず、この環境の項目（`USER` から決まるアカウント名と、保存先のパスから決まるサービス名）が確定を始めたときと同じかを見る。
    違えば別の項目を扱うことになるので、何も消さずに記録を残して止まる。同じなら、確定を始めたときの登録の世代が今も同じか
    （壊れていた登録は、確定自身が `account.json` を途中のディレクトリへ移したときだけ、無い状態も同じとみなす）、
    名前が API キーと重ならないか、同じメールアドレスと組織の別の登録が無いかを見て、外れれば確定を捨てる。"""
    target = _target(store, name, environ)
    if account_register.commit_keys(store, name, environ) != rec["keychain"]:
        raise LoginError(
            "precondition",
            f"確定を始めたときと Keychain の項目の名前が違う（USER か保存先の指定が違う）。途中の登録はそのまま残した。"
            f"確定を始めたときと同じ USER と保存先で ndf relay account add {name} を実行し直す",
        )
    old = rec["old_generation"]
    if current != old and not (old == "" and current is None and account_register.set_aside_by_commit(store, name)):
        account_register.abandon(target, rec, _start_over(name, f"確定を止めている間に {name} の登録が外されたか置き換わった"))
    if name in reg.key_names(store):
        account_register.abandon(target, rec, LoginError("invalid", f"名前が登録済み API キーと重なる: {name}。途中の登録を捨てた"))
    who = account_register.commit_identity(rec)
    owner = owner_of(store, who.email, who.org_id, other_than=name)
    if owner:
        account_register.abandon(target, rec, LoginError("refused", f"同じメールアドレスと組織で登録済み: {owner}。途中の登録を捨てた"))


def _resume_started(store: Path, name: str, environ: Mapping[str, str], rec: dict[str, Any]) -> tuple[Optional[dict[str, Any]], bool]:
    """`stage=started` の実行し直しの続け方。(本登録の項目へ書く中身, 書き込みが済んでいるか)。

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
    """`stage=started` の実行し直しで、本登録の項目へ書く中身を途中の項目から読み直す。(中身, None) か (None, 続けられない理由)。

    項目が無いか、中身が確定を始めたときに読んだもの（記録の `pending_digest`）と違えば続きに使えない。中身の違う項目は、
    止まっている間に置き換わったもので、この登録の資格情報と確かめられないので本登録へ書かない。読めなければ途中の項目も
    記録も消さずに決定 8 の文で止まる（ロックを解除して実行し直す）。"""
    got = account_files.item_read(_target(store, name, environ, pending=True))
    if account_files.item_missing(got):
        return None, _start_over(name, "途中の資格情報が無くなっていた")
    account_register.require_ok(got, name)
    body = account_files.parse_body(got.value)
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

    呼ぶ側は同じ名前の取得の排他を持つ（`cli_account._fetching`）。登録し直しの判定は、その排他を更新の証拠にしない。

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
        with reg.locked(store, name):  # 使用中・登録し直せない名前ではログインを始めない（認可を済ませた後に拒まない）
            if not _admit_renewal(store, name, environ, now):
                _admit(store, name, environ, now)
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
    `Purged.left`（利用者への知らせ）を返し、呼び手は登録を外して知らせる（利用者に実行し直しを求めない。Value 1）。
    `security` が失敗すれば `Purged.blocked`（原因の種類, 文）で、呼び手は登録を外さずに止まる。

    2 回目の起動は、識別子の項目が見つからないときだけ増える。待つ上限は削除と合わせて 1 回分（`relay.keychain-prompt`）を
    共有する。採らなかった案: 引かずに「残っているかもしれない」と毎回知らせる（起動は増えないが、項目が無い普通の実行し直しでも
    確かめられない警告を出し、claude の更新で識別子が外れた資格情報が残っても、残ったかどうかを利用者が自分で調べることになる）。"""
    target = _target(store, name, environ)
    mark = _own_mark(store, name)
    spent = 0.0
    if mark is not None:
        got = account_files.item_delete(target, mark=mark)
        if account_register.keychain_failed(got):
            return reg.Purged(blocked=_removal_failure(got, name))
        if account_files.item_deleted(got):
            return reg.Purged()  # 主キーの項目は識別子の付いたこの項目だった（主キーは一意）
        spent = got.seconds
    left = account_files.item_present(target, spent)
    if account_files.item_missing(left):
        return reg.Purged()
    if account_register.keychain_failed(left):
        return reg.Purged(blocked=_removal_failure(left, name))
    key = account_files.item_key(target)
    return reg.Purged(
        left=f"Keychain に、この登録の確定が付けた識別子を持たない項目（アカウント名 {key['account']}・サービス名 {key['service']}）が"
        f"残っている。NDF が作ったと確かめられないので消していない（登録は外した）。不要なら、キーチェーンアクセスでアカウント名と"
        f"サービス名の両方が一致する項目を確かめて消す"
    )
