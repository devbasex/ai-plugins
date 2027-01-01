"""`ndf relay account` のサブコマンド（子の claude を起動するアカウントの指定と、アカウント・従量の接続の登録。#3569）。

`relay/cli.py` から分けた。結果 JSON の tool の名前は `ndf relay` と同じ。
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import signal
import sys
import threading
import time
from warnings import catch_warnings, simplefilter
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Optional, Sequence

from ndf import cli, identity
from ndf.contracts import result
from ndf.domains.relay import (
    account_admin,
    account_budget,
    account_choice,
    account_files,
    account_fresh,
    account_lease,
    account_login,
    account_table,
    account_to_file,
    account_training,
    account_metered,
    account_registry,
    accounts,
    key_helper,
    launch_target,
    login_expiry,
    wrapper_winsize,
)

# 結果 JSON の tool の名前はサブコマンドの名前（SSOT は `cli.COMMANDS`）
TOOL = cli.tool_of(f"{__package__}.cli")
ACCOUNT_COMMANDS = {
    "use": "子の claude を起動するアカウントを指定する",
    "show": "今選ばれるアカウント（環境変数 → 指定）を出す",
    "clear": "指定を消す",
    "api-key-helper": "API キーの子の apiKeyHelper（キーだけを標準出力へ出す。ラッパーが起動引数に載せる）",
    "config-gate": "API キーの子の ConfigChange の hook（確かめた設定から接続先などを変える保存を反映の前に拒む）",
}


def run(args: argparse.Namespace) -> int:
    """`ndf relay account` の振り分け（指定の use・show・clear と、登録のサブコマンド）。"""
    if args.account_action == "api-key-helper":
        return _acc_key_helper(args)
    if args.account_action == "config-gate":
        return _acc_config_gate(args)
    if args.account_action in ACCOUNT_REGISTRY_HANDLERS:
        return _account_registry(args)
    state_dir = identity.load().state_dir
    if args.account_action == "use":
        accounts.use(state_dir, args.name)
        # 利用者が直して指定したアカウントを、外した間の残りで飛ばさない（I8）。指定は済んだので、解けなくても成功で返して警告に分ける
        warnings = _cleanup(lambda: accounts.unhold(state_dir, args.name), "外した間を解けなかった（指定は保存した。打ち直してよい）")
        return result.emit(result.result(TOOL, result.OK, f"アカウント {args.name} を指定した", warnings=warnings))
    if args.account_action == "clear":
        done = accounts.clear(state_dir)
        return result.emit(result.result(TOOL, result.OK, "指定を消した" if done else "指定は無かった"))
    name = accounts.chosen(os.environ, state_dir)
    return result.emit(result.result(TOOL, result.OK, f"選ばれるアカウント: {name or '（claude の既定）'}", items=[{"account": name}]))


def _metered_key(environ: Mapping[str, str], fp: str) -> Optional[str]:
    """環境変数の設定が API キーの設定で、キーの SHA-256 が `fp` と同じならキーの値。無い・解けない・違えば None。"""
    raw = account_registry.declared_env(environ)
    if raw is None:
        return None
    try:  # ラッパーの `_metered` と同じ検証（詳細設計書の「従量の接続の設定の検証」）
        decl = account_registry.parse_declared(raw)
    except account_registry.DeclError:  # noqa: NDF401 利用者の入力: 使えない設定ではキーを出さない
        return None
    if account_registry.metered_kind(decl) != account_registry.API_KEY_KIND:
        return None
    key = decl["ANTHROPIC_API_KEY"]
    return key if key_helper.fingerprint(key) == fp else None


def _book_key(name: str, generation: Optional[str]) -> Optional[str]:
    """登録簿のキーの値。世代が起動のときと同じで、使い方が `off` でないときだけ。出さないときは標準エラーへ名前だけの理由を出す。"""
    store = account_registry.store_dir(os.environ)
    try:
        if generation is None:
            raise account_registry.AccountError("--generation が無い")
        return account_registry.key_value(store, name, generation)
    except account_registry.AccountError as exc:  # 利用者の入力: 出さない理由は名前だけ（キーの値は誤りの文に入らない）
        sys.stderr.write(f"ndf-relay: API キー {name} を出さない（{exc}）\n")
        return None


def _acc_key_helper(a: argparse.Namespace) -> int:
    """`api-key-helper metered <指紋>`・`api-key-helper <名前> --generation <世代>`。合うキーだけを標準出力へ出し、ほかは何も出さずに
    終了コード 1（別冊の「環境変数の設定の API キー」、詳細設計書の `_acc_key_helper`）。

    記録先と ID は起動引数の `--record`・`--id` だけから決め（両方か、どちらも無いか）、ある起動は記録の錠の中で払い出しを照らす。
    払い出しのたびに `--pin` の固定のファイルの設定と今の設定を比べ、違えば出さない（記録には `cause: pin` の行。別冊の
    「確かめた設定への固定」）。`--record` の無い起動（入れ子の `claude -p`）は、出す前に同じ名前の `.pin.ok` を作る。
    標準エラーと記録にキーの値も指紋も出さない。
    """
    if (a.record is None) != (a.id is None):
        return 1
    got: list[Optional[str]] = [None]

    def fetch() -> Optional[str]:
        if a.target == account_registry.METERED:
            got[0] = _metered_key(os.environ, a.fingerprint) if a.fingerprint and a.generation is None else None
        else:
            got[0] = _book_key(a.target, a.generation) if a.fingerprint is None else None
        return got[0]

    def pinned() -> bool:
        return a.pin is not None and key_helper.pin_ok(Path(a.pin))

    if a.record is not None:  # 固定の検証とキーの読みは記録の錠の中で打つ（錠を待つ間に変わった設定・登録簿で出さない）
        if not key_helper.pay(Path(a.record), a.id, fetch, time.time, pinned=pinned):
            return 1
    elif fetch() is None or not pinned() or not _mark_payout(Path(a.pin)):
        return 1
    key = got[0]
    if key is None:
        return 1
    sys.stdout.write(key)
    return 0


def _mark_payout(pin: Path) -> bool:
    """入れ子の `claude -p` の払い出しのマーク（固定のファイルと同じ名前の `.pin.ok`。0600）を作る。作れなければ偽。"""
    mark = pin.with_name(pin.name.removesuffix(".json") + ".ok")
    try:
        os.close(os.open(mark, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600))
    except OSError:  # noqa: NDF401 ファイル: マークを作れなければキーを出さない
        return False
    return True


def _acc_config_gate(a: argparse.Namespace) -> int:
    """`config-gate --pin <固定のファイル>`（`ConfigChange` の hook）。比べる範囲を変える保存を終了コード 2 で拒み、ほかは 0。

    標準入力の `source` と `file_path` で決める。`file_path` が無い・固定のファイルに無いパス・読めない・JSON の object でない・
    比べる範囲の SHA-256 が固定のファイルと違うとき、標準入力と固定のファイルを読めないときに拒む。拒んだら、記録先のある起動では
    記録へ `gate` の行を足す（別冊の「反映の前に拒む」）。`skills` と、拒めない管理の設定（`policy_settings`）は通す（別冊の「拒めない変更」）。
    """
    if (a.record is None) != (a.id is None):
        return 2
    try:
        event = json.loads(sys.stdin.read())
    except (OSError, ValueError):  # 利用者の入力: 読めない入力の変更は通さない
        event = None
    source = event.get("source") if isinstance(event, dict) else None
    if source in ("skills", "policy_settings"):  # skills は比べる範囲の項目を持てない。管理の設定は Claude Code が拒ませない
        return 0
    path = event.get("file_path") if isinstance(event, dict) else None
    want = key_helper.pin_has(Path(a.pin), path) if isinstance(path, str) and path else None
    if want is not None and key_helper.file_sha(Path(path)) == want:
        return 0
    if a.record is not None:
        key_helper.gate(key_helper.Record(Path(a.record), a.id, (0, 0)), str(source or "設定ファイル"))
    return 2


def _capacity_arg(v: str) -> Optional[float]:
    """スロットの引数（正の数か `-`）。`-` は None。"""
    if v == "-":
        return None
    x = account_registry.parse_number(v)
    if x is None or not 0 < x < float("inf"):
        raise account_registry.AccountError(f"スロットは正の数（USD）か - で渡す: {v}")
    return x


def _cleanup(run: Callable[[], None], what: str) -> list[str]:
    """確定した操作の後の記録の後始末を打つ。失敗は結果の警告の 1 行にし、確定した操作を失敗にしない（打ち直しで認証を繰り返させない）。"""
    try:
        run()
    except OSError as exc:  # 錠の待ちきれない（TimeoutError）・消せない
        return [f"{what}: {exc}"]
    return []


def _forget_after(state_dir: Path, store: Path, name: str, warnings: list[str]) -> Callable[[Optional[str]], bool]:
    """登録簿の排他の中で、操作した登録の前の世代の記録を消す呼び出し（I8）。失敗は `warnings` に足して偽を返す。

    macOS の登録は偽を受けると確定の記録を残し、同じ名前の次の `account add` が片付け直す（#5138）。"""

    def run(gone: Optional[str]) -> bool:
        if gone is None:
            return True
        what = "前の登録の使用率・外した間・上限の記録を消せなかった（登録の操作は済んだ。打ち直さない）"
        failed = _cleanup(lambda: accounts.forget(state_dir, store, name, gone), what)
        warnings.extend(failed)
        return not failed

    return run


@contextmanager
def _fetching(store: Path, name: str) -> Iterator[None]:
    """世代を変える操作の前に、同じ名前の取得の排他を待って取る（I16）。取れなければ `AccountLockTimeout`。

    形の違う名前は排他を取らずに通し、名前の検査は呼んだ操作に任せる。
    """
    if not account_registry.valid_name(name):
        yield
        return
    with accounts.fetch_lock(store, name, accounts.fetch_wait()) as got:
        if not got:
            raise account_registry.AccountLockTimeout("使用率の取得が終わらない。少し待ってから打ち直す")
        yield


def _local_time(iso: str) -> str:
    """ISO 8601 の時刻を利用者の時刻帯の `月-日 時:分` にする。"""
    return datetime.fromisoformat(iso).astimezone().strftime("%m-%d %H:%M")


def _code_retry(store: Path, name: str) -> str:
    """認可コードの入力を読まずに止めたときの打ち直しの手順。待機中のログインの有無と期限で分ける（`name` は検査済み）。"""
    until = account_login.waiting_until(store, name, time.time())
    if until is None:
        return f"待機中のログインが無いか期限が切れている。ndf relay account add {name} を --code なしで打って始め直す"
    return f"待機中のログインは {_local_time(until)} まで残っている。それまでに ndf relay account add {name} --code - を打ち直して貼る"


def _code_guide(name: str, url: str, expires_at: str) -> str:
    """端末で出す、認可コードを渡す手順の案内（#5236 の事象 2）。URL は単独の 1 行に 1 回、期限は利用者の時刻帯で出す。"""
    until = _local_time(expires_at)
    return "\n".join(
        [
            f"{name} のログインを始めました。{until} までに次の 2 つを行ってください。",
            "",
            "1. 次の URL をブラウザで開いて認可する",
            f"   {url}",
            "",
            "2. 表示された認可コードを、次のコマンドを打って貼る（画面には出ません）",
            f"   ndf relay account add {name} --code -",
        ]
    )


def _acc_add(store: Path, a: argparse.Namespace) -> int:
    account_registry.check_name(a.name)  # 案内に埋める前に名前を確かめる（通らない入力は案内へ入れない）
    code = (
        (_stdin_secret("認可コード（表示しない）: ", lambda: _code_retry(store, a.name)) if a.code == "-" else a.code)
        if a.code is not None
        else None
    )
    warnings: list[str] = []
    forget = _forget_after(identity.load().state_dir, store, a.name, warnings)
    with _fetching(store, a.name):
        got = account_login.add(store, a.name, code, os.environ, settle=lambda old, _new: forget(old))
    if got.needs_code:
        detail = f"認可の URL: {got.url} をブラウザで開き、出た認可コードを {got.expires_at} までに渡す: printf '%s\\n' '<コード>' | ndf relay account add {a.name} --code -"
        return result.emit(
            result.stopped(
                TOOL, "input_missing", detail, items=[{"name": a.name, "kind": "oauth", "url": got.url, "expires_at": got.expires_at}]
            ),
            text=_code_guide(a.name, got.url, got.expires_at),
        )
    who = f"{got.email}・{got.org_name}" if got.org_name else got.email
    return result.emit(
        result.result(
            TOOL,
            result.OK,
            f"登録した: {a.name}（{who}）",
            items=[{"name": a.name, "kind": "oauth", "email": got.email, "org_name": got.org_name}],
            warnings=warnings,
        )
    )


def _acc_bedrock(store: Path, a: argparse.Namespace) -> int:
    asked = account_metered.Target(a.profile or "", a.region or "", a.model or "")  # noqa: NDF501 利用者の入力: 省いた欄は空で渡し、候補を添えて止める
    row = account_metered.add_bedrock(store, os.environ, asked, a.yes)
    return result.emit(
        result.result(TOOL, result.OK, f"登録した: 従量の接続（Bedrock・{'・'.join(row['details'].values())}）", items=[row])
    )


def _ask_admin(a: argparse.Namespace) -> account_admin.Ask:
    """管理用の資格情報の用意のしかた（Admin API キーは `--admin-key` のときだけ標準入力の 1 行から読む）。"""
    pasted = None
    if a.admin_key:
        pasted = _stdin_secret("Admin API キーの値（表示しない）: ", lambda: "結び付けていない。もう一度実行する").strip()
        if not pasted:
            raise account_metered.MeteredError("input_missing", "Admin API キーの値を標準入力で渡す")
    return account_admin.Ask(a.org, pasted, a.install_ant)


def _use_warning(use: str) -> list[str]:
    return (
        []
        if use in ("always", "near-limit")
        else ["API キーの使い方が off なので使わない。ndf relay account api-key-use near-limit で使う側にする"]
    )


def _acc_grant(store: Path, a: argparse.Namespace) -> int:
    grant = account_budget.parse_grant(a.usd, a.granted_at, a.expires_at)
    assert grant is not None  # 3 つとも必須の引数
    row = account_budget.add_grant(store, a.name, grant)
    use = row.pop("use")
    return result.emit(
        result.result(TOOL, result.OK, f"付与を登録した: {a.name} {grant.usd:g} ドル", items=[row], warnings=_use_warning(use))
    )


def _acc_admin(store: Path, a: argparse.Namespace) -> int:
    row = account_admin.link(store, os.environ, a.name, _ask_admin(a))
    return result.emit(result.result(TOOL, result.OK, f"消費を読む資格情報を結び付けた: {a.name}（組織 {row['org']}）", items=[row]))


def _acc_api_key(store: Path, a: argparse.Namespace) -> int:
    usd = account_metered.amount(a.monthly)
    grant = account_budget.parse_grant(a.grant, a.granted_at, a.expires_at)
    if grant is not None and not a.admin_key:
        account_admin.ensure_ant(a.install_ant)  # キーの値を読む前に、導入の同意を得る
    key = account_metered.read_key(
        a.key_file,
        "" if a.key_file else _stdin_secret("API キーの値（表示しない）: ", lambda: "登録していない。打ち直すか --key-file で渡す"),
    )
    ask = _ask_admin(a)
    req = account_metered.KeyRequest(a.name, a.account, key, usd, grant.row() if grant else None)
    row = account_metered.add_api_key(store, os.environ, req)
    note = "組織に買ったクレジットか自動チャージがあると、月の API クレジットを使い切った後もそちらから払われる（Console の spend limit で抑える）"
    warnings = [note]
    if grant is None:
        warnings.append(
            f"対話の会話では使えない。使うのは claude -p（ndf run など）だけで、付与の額と期間が無いので復帰先にだけ使う。ndf run の並びに入れるなら ndf relay account api-key-grant {a.name} で付与を登録する"
        )
    else:
        warnings += _use_warning(str(account_registry.read_book(store).get("use")))
        row.update(account_budget.list_cells(account_budget.Budget(a.name, account_budget.READY, grant)))
    if grant is not None or ask.admin_key:
        try:
            row.update(account_admin.link(store, os.environ, a.name, ask))
        except account_metered.MeteredError as exc:  # キーの登録は済んでいる。残りの手順だけを案内する
            warnings.append(
                f"{exc}。キーは登録した（ndf run の復帰先にだけ使う）。端末で ndf relay account api-key-admin {a.name} を打つと続きから進む"
            )
    return result.emit(result.result(TOOL, result.OK, f"登録した: {a.name}（アカウント {a.account}）", items=[row], warnings=warnings))


class SecretUnread(Exception):
    """端末から秘密を読まずに止めた。`kind` は結果の原因の種類（`precondition`・`input_missing`）。"""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def _stdin_secret(prompt: str, again: Callable[[], str]) -> str:
    """標準入力の秘密の 1 行（API キー・認可コード）。端末からは表示せずに読む（画面と端末の記録へ残さない）。

    端末の表示を止められない（`getpass.GetPassWarning`。止めずに読むと貼った値が画面に出る）なら読む前に、入力が閉じられた
    （Ctrl+D の `EOFError`）なら、`again` が組む打ち直しの手順を添えて `SecretUnread` で止める。"""
    if not sys.stdin.isatty():
        return sys.stdin.readline()
    with catch_warnings():
        simplefilter("error", getpass.GetPassWarning)  # 表示を止められないと分かった時点（読む前）で例外にする
        try:
            return getpass.getpass(prompt, stream=sys.stderr)
        except getpass.GetPassWarning as exc:
            raise SecretUnread(
                "precondition", f"端末の表示を止められないので読まなかった（貼ると画面に出る）。表示を止められる端末で次を行う: {again()}"
            ) from exc
        except EOFError as exc:
            print(file=sys.stderr)  # 閉じた入力の行を終える
            raise SecretUnread("input_missing", f"入力が閉じられた（値を受け取っていない）。{again()}") from exc


def _acc_monthly(store: Path, a: argparse.Namespace) -> int:
    row = account_metered.set_monthly(store, a.name, account_metered.amount(a.usd, allow_zero=True))
    usd = row["monthly_usd"]
    return result.emit(
        result.result(TOOL, result.OK, f"月の額を外した: {a.name}" if usd is None else f"月の額: {a.name} {usd:g} ドル", items=[row])
    )


def _acc_use(store: Path, a: argparse.Namespace) -> int:
    row = account_metered.set_use(store, a.mode, account_metered.weekly_at(a.weekly_at))
    return result.emit(result.result(TOOL, result.OK, f"API キーの使い方: {row['use']}（閾値 {row['weekly_at']:g}%）", items=[row]))


class _Terminated(KeyboardInterrupt):
    """一覧の取得の間に受けた `SIGTERM`。中断（`KeyboardInterrupt`）と同じ後始末（新しい開始を止め、始めた認証の書き込みの保存を待つ）を通す。"""


class _StopRequests:
    """一覧の取得の間に受けた中断（`SIGINT`）と終了の要求（`SIGTERM`）。

    最初の 1 つだけを例外にして後始末へ移らせ、後から届いたものは覚えるだけにする。後から届いた分まで例外にすると、
    後始末へ移る途中や保存を待つ間に抜けてしまい、新しいトークンを保存できない。

    ハンドラーは標準エラーへ書かない。読み手が止まって満杯になったパイプへの書き込みはブロックする。そうなると、
    後始末（新しい取得の停止）へ移れず、保存が済んでも終われない。
    """

    def __init__(self) -> None:
        self.stopping = False  # 後始末へ移った（後から届いたものは例外にしない）
        self.terminate = False  # `SIGTERM` を受けた（保存を待った後に送り直す）

    def on_signal(self, signum: int, frame: Any) -> None:
        if signum == signal.SIGTERM:
            self.terminate = True
        if not self.stopping:
            self.stopping = True
            raise _Terminated() if signum == signal.SIGTERM else KeyboardInterrupt()


# 囲んだ間だけハンドラーを替えるシグナルと、替えてよい元のハンドラー（既定の扱いのときだけ替え、無視やほかのハンドラーを上書きしない）
_STOP_SIGNALS = ((signal.SIGINT, signal.default_int_handler), (signal.SIGTERM, signal.SIG_DFL))


@contextmanager
def _stop_after_saving() -> Iterator[None]:
    """囲んだ間だけ、中断と終了の要求を `_StopRequests` で受ける。抜けるときにハンドラーを戻し、`SIGTERM` を受けていれば送り直す。

    既定の扱いのままだと、`SIGTERM` は、認可サーバーが旧トークンを無効にしてから新しいトークンを保存するまでの間でも
    すぐに終わり、新しいトークンを失う（再ログインが要る）。送り直しは、`fetch_fresh_all` が始めた書き込みの保存を待って
    抜けた後に行う。主スレッドでなければハンドラーを替えられないので、何もしない。
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    stop = _StopRequests()
    replaced = {s: default for s, default in _STOP_SIGNALS if signal.getsignal(s) is default}
    for s in replaced:
        signal.signal(s, stop.on_signal)
    try:
        yield
    finally:
        stop.stopping = True  # 抜ける間に届いたものは覚えるだけにする
        for s, previous in replaced.items():
            signal.signal(s, previous)
        if stop.terminate:
            signal.raise_signal(signal.SIGTERM)  # 保存を待った後に、元の扱いで終わる


def _with_cells(rows: list[Any], budgets: Sequence[account_budget.Budget], ends: Mapping[str, Optional[float]]) -> list[Any]:
    """一覧の行に、API キーは予算の値、アカウントは資格情報の期限（再登録が必要・読めないものは null）を足す。"""
    by_key = {b.name: b for b in budgets}

    def cells(r: Mapping[str, Any]) -> dict[str, Any]:
        if r["kind"] == "oauth":
            return {login_expiry.EXPIRES: login_expiry.expiry_cell(ends.get(r["name"]))}
        if r["kind"] == "api_key" and r["name"] in by_key:
            return account_budget.list_cells(by_key[r["name"]])
        return {}

    return [{**r, **cells(r)} for r in rows]


def _acc_list(store: Path, a: argparse.Namespace) -> int:
    state_dir = identity.load().state_dir
    since, deadline = time.time(), account_fresh.fresh_deadline(time.monotonic())  # 打った時刻より後に取れた値だけを出す

    usages: list[Any] = []  # 取れた使用率の行（表を起動に使う順に並べる。#5933）

    def fetched(generations: Mapping[str, str]) -> tuple[list[Any], Mapping[str, account_fresh.Fresh]]:
        with _stop_after_saving():
            got = account_fresh.fetch_fresh_all(store, generations, since, deadline)
        usages[:] = account_fresh.fresh_rows(got)[0]
        return usages, got

    rows, warnings = account_registry.list_rows(store, os.environ, accounts.pinned(state_dir), fetched)
    budgets = account_budget.budgets(store, os.environ, time.time())
    # 期限は、使用率の取得がトークンを更新した後の資格情報から読む
    rows = _with_cells(rows, budgets, account_choice.refresh_ends(store, account_choice.loaded(store), os.environ))
    names = [u.name for u in usages]
    if account_registry.recovery_keys(store):  # 使い方が off のキーは起動に使わない
        usages += [b.usage() for b in budgets if b.fits]
    rows = account_training.with_training(store, rows, os.environ, time.time())  # 使用率の取得がトークンを更新した後に読む
    rows = account_table.use_order(rows, usages, account_choice.need(account_lease.CALL), account_choice.busy(store, names))
    # 待っても直らない行には直し方を 1 行添える（起動の知らせと同じ文。#5215 の受け入れ条件 3）
    warnings += [launch_target.RELOGIN_LINE.format(name=r["name"]) for r in rows if r.get("state") == account_registry.RELOGIN_STATE]
    warnings += account_budget.notes(budgets)
    metrics = {"accounts": sum(r["kind"] == "oauth" for r in rows), "keys": sum(r["kind"] == "api_key" for r in rows)}
    summary = f"登録: アカウント {metrics['accounts']} 件・API キー {metrics['keys']} 件" if rows else "登録済みのアカウントは無い"
    obj = result.result(TOOL, result.OK, summary, items=rows, metrics=metrics, warnings=warnings)
    size = wrapper_winsize.dims()
    return result.emit(obj, text=account_table.list_text(obj, size[1] if size else None))


def _acc_capacity(store: Path, a: argparse.Namespace) -> int:
    row = account_registry.set_capacity(store, a.name, _capacity_arg(a.five), _capacity_arg(a.seven))
    return result.emit(result.result(TOOL, result.OK, f"スロットの大きさを定義した: {a.name}", items=[row]))


def _item_ops(store: Path, name: str) -> Optional[account_registry.ItemOps]:
    """macOS（本登録の項目が Keychain にある）のときだけ、項目の対象の確かめと、今の登録の確定が付けた識別子を持つ項目だけの削除を返す。

    渡すと `remove_account` は `release`（ログアウト）を呼ばない。"""
    if not account_files.keeps_in_keychain():
        return None
    return account_registry.ItemOps(
        guard=lambda: account_login.check_item(store, name, os.environ),
        purge=lambda: account_login.purge_item(store, name, os.environ),
    )


def _acc_remove(store: Path, a: argparse.Namespace) -> int:
    name = a.target
    valid = account_registry.valid_name(name)
    # 残りは 1 度だけ見て、経路の判定と remove_account の両方に使う。読み直すと、間にほかの端末が残りを片付けて登録し直したとき
    # 打ち直しの削除が新しい登録を外してしまう
    seen = valid and account_registry.removing(store, name)
    oauth = valid and (seen or name in account_registry.names(store))
    if valid and not oauth:
        # 残りを見てから一覧を読むまでに、ほかの端末の削除が登録を残りの場所へ移したかもしれない。登録と残りの両方が
        # 見えないときだけ、取得の排他と登録の排他の下で見直してから API キーの削除へ回す（最初に見た残りはそのまま使う）
        with _fetching(store, name), account_registry.locked(store, name):
            seen = account_registry.removing(store, name)
            appeared = not seen and name in account_registry.names(store)
        if appeared:
            # 待つ間にほかの端末の追加（account add の --code）が同じ名前を登録した。その資格情報は消さず、何も変えずに止まる
            detail = f"取得と登録の排他を待つ間に同じ名前の OAuth の登録ができた（何も外していない）。外すなら ndf relay account remove {name} をもう一度打つ"
            return result.emit(result.stopped(TOOL, "store_in_use", detail, items=[{"name": name, "kind": "oauth"}]))
        oauth = seen
    if not oauth:
        row = account_metered.remove(store, name)
        return result.emit(result.result(TOOL, result.OK, f"外した: {name}", items=[row]))

    def release() -> bool:
        # 登録の排他の中で呼ばれる。古い claude ではログアウトできないまま登録だけを外さない。登録も symlink も残して止まる（#3691）
        claude = shutil.which(account_login.claude_adapter.CLAUDE)
        if claude is not None:
            account_login.require_claude(claude, account_login.auth_env(os.environ, account_registry.account_dir(store, name)))
        account_registry.detach(store, name)  # logout が設定ディレクトリの中を消す前に、共有の項目への symlink を外す
        return account_login.logout(store, name, os.environ)

    warnings: list[str] = []
    # 残りは取得の排他を待つ前に見た（上の seen）。待つ間にほかの端末が残りを片付けても、この呼び出しは残りの後始末だけで返す
    with _fetching(store, name):
        forget = _forget_after(identity.load().state_dir, store, name, warnings)
        got = account_registry.remove_account(store, name, release, forget, seen=seen, item=_item_ops(store, name))
    if got.blocked:
        kind, detail = got.blocked
        return result.emit(result.stopped(TOOL, kind, detail, items=[{"name": name, "kind": "oauth"}]))
    item = {"name": name, "kind": "oauth"}
    if got.leftovers:
        # 前の削除が消し残した世代だけを消した。今の登録は外していない（外すのは残りが無くなった後の削除）
        if got.kept:
            warnings.append(
                f"同じ名前の今の登録は残した（前の削除の後に登録し直された）。外すなら ndf relay account remove {name} をもう一度打つ"
            )
        return result.emit(result.result(TOOL, result.OK, f"外した登録の残りを消した: {name}", items=[item], warnings=warnings))
    if got.item_left:
        warnings.insert(0, got.item_left)
    if got.logged_out is False:
        warnings.insert(0, "claude auth logout が通らなかった（登録は外した）")
    return result.emit(result.result(TOOL, result.OK, f"外した: {name}", items=[item], warnings=warnings))


def _acc_to_file(store: Path, a: argparse.Namespace) -> int:
    account_registry.check_name(a.name)
    if not a.yes:
        detail = f"{account_to_file.WEAKER}。よければ ndf relay account to-file {a.name} --yes を実行する"
        return result.emit(result.stopped(TOOL, "input_missing", detail, items=[{"name": a.name, "kind": "oauth"}]))
    with _fetching(store, a.name):
        account_to_file.move(store, a.name, os.environ)
    item = {"name": a.name, "kind": "oauth"}
    return result.emit(
        result.result(TOOL, result.OK, f"資格情報をファイルへ移した: {a.name}", items=[item], warnings=[account_to_file.WEAKER])
    )


def _acc_check(store: Path, a: argparse.Namespace) -> int:
    row = account_metered.check(store, os.environ, a.target)
    return result.emit(result.result(TOOL, result.OK, f"呼べる: {a.target}", items=[row]))


class AccountSub(NamedTuple):
    """アカウントの登録のサブコマンドの 1 つ（名前・説明・ハンドラ）。"""

    name: str
    text: str
    handler: Callable[[Path, argparse.Namespace], int]


# アカウントと従量の接続の登録のサブコマンド（旧い保存先と同じ。#3569）
ACCOUNT_REGISTRY = (
    AccountSub("add", "OAuth のアカウントを登録する（--code なしで認可の URL を出し、--code で認可コードを渡す）", _acc_add),
    AccountSub("add-bedrock", "Bedrock の従量の接続を確かめて保存する", _acc_bedrock),
    AccountSub("add-api-key", "API キーを確かめて保存する（値は標準入力か --key-file）", _acc_api_key),
    AccountSub("api-key-grant", "API キーの付与（額・付与の日時・有効期限）を登録する（次の付与もこれで足す）", _acc_grant),
    AccountSub(
        "api-key-admin", "API キーの消費を読む管理用の資格情報を用意する（ant の org:admin のサインインか Admin API キー）", _acc_admin
    ),
    AccountSub("api-key-monthly", "API キーの月の額を定義する（0 で外す）", _acc_monthly),
    AccountSub("api-key-use", "API キーの使い方（claude -p だけが使う）と閾値を読む・書く", _acc_use),
    AccountSub("list", "登録したアカウント・従量の接続・API キーの一覧", _acc_list),
    AccountSub("capacity", "アカウントの 5 時間と週のクォータの大きさを定義する（- で外す）", _acc_capacity),
    AccountSub("to-file", "macOS で、アカウントの資格情報を Keychain からファイルへ移す（コンテナと登録簿を共有するとき）", _acc_to_file),
    AccountSub("remove", "アカウント・従量の接続（metered）・API キーの登録を外す", _acc_remove),
    AccountSub("check", "従量の接続（metered）か API キーが呼べるかを確かめる（状態は記録しない）", _acc_check),
)
ACCOUNT_REGISTRY_HANDLERS = {sub.name: sub.handler for sub in ACCOUNT_REGISTRY}


def _account_registry(args: argparse.Namespace) -> int:
    """登録のサブコマンドを動かす。使い方の誤りは invalid、使用の届けのある名前の登録・削除は refused、待ちきれない排他は store_in_use、書けない保存先は unknown で止まる。"""
    try:
        return ACCOUNT_REGISTRY_HANDLERS[args.account_action](account_registry.store_dir(os.environ), args)
    except account_metered.MeteredError as exc:
        return result.emit(result.stopped(TOOL, exc.kind, str(exc), items=exc.items))
    except (account_login.LoginError, SecretUnread) as exc:
        return result.emit(result.stopped(TOOL, exc.kind, str(exc)))
    except account_registry.NotRegistered as exc:
        return result.emit(result.stopped(TOOL, "refused", str(exc)))
    except account_registry.AccountInUse as exc:
        # その名前の設定ディレクトリを動いている子か NDF が起動した `claude -p` が使っている（I10）。何も変えずに止める
        return result.emit(result.stopped(TOOL, "refused", str(exc)))
    except account_registry.AccountLockTimeout as exc:
        return result.emit(result.stopped(TOOL, "store_in_use", str(exc)))  # 書かずに返す。打ち直さず人へ戻す
    except OSError as exc:
        return result.emit(result.stopped(TOOL, "unknown", f"アカウントの保存先へ書けない: {exc}"))


def parser(sub: Any, help_text: str) -> None:
    """`account` のサブコマンドの parser を `sub` へ足す（`help_text` は `ndf relay` の一覧の説明）。"""
    texts = {**ACCOUNT_COMMANDS, **{s.name: s.text for s in ACCOUNT_REGISTRY}}
    acc = sub.add_parser("account", help=help_text, description="サブコマンド: " + " / ".join(f"{k}（{v}）" for k, v in texts.items()))
    acc_sub = acc.add_subparsers(dest="account_action", required=True)
    p = {name: acc_sub.add_parser(name, help=text, description=text) for name, text in texts.items()}
    p["use"].add_argument("name")
    p["api-key-helper"].add_argument("target", help="metered か API キーの名前")
    p["api-key-helper"].add_argument("fingerprint", nargs="?", help="キーの値の SHA-256 の 16 進（metered だけ）")
    p["api-key-helper"].add_argument("--generation", help="起動のときの登録簿のキーの世代（API キーの名前だけ）")
    p["api-key-helper"].add_argument("--record", help="払い出しの記録（ラッパーが作る）")
    p["api-key-helper"].add_argument("--id", help="helper の ID")
    p["api-key-helper"].add_argument("--pin", help="確かめた設定への固定のファイル（ラッパーと、NDF が起動する claude -p の確かめが作る）")
    p["config-gate"].add_argument("--pin", required=True, help="確かめた設定への固定のファイル")
    p["config-gate"].add_argument("--record", help="払い出しの記録（ラッパーが作る）")
    p["config-gate"].add_argument("--id", help="helper の ID")
    p["add"].add_argument("name", help="アカウントの名前（英小文字・数字・- と _ の 32 字まで）")
    p["add"].add_argument("--code", help="認可コード。- なら標準入力の 1 行（引数と記録に残さない）")
    for opt, text in (("--profile", "AWS のプロファイル"), ("--region", "地域（省けばプロファイルの region）"), ("--model", "モデルの ID")):
        p["add-bedrock"].add_argument(opt, help=text)
    p["add-bedrock"].add_argument("--yes", action="store_true", help="確かめが通れば保存する（前の設定を置き換える）")
    p["add-api-key"].add_argument("name", help="API キーの名前")
    p["add-api-key"].add_argument("--account", required=True, help="結び付ける登録済みアカウント")
    p["add-api-key"].add_argument("--key-file", help="キーの値を 1 行目に持つファイル（省けば標準入力の 1 行）")
    p["add-api-key"].add_argument("--monthly", help="月の額（ドル）")
    p["add-api-key"].add_argument("--grant", help="付与の額（ドル）。渡すと、続けて管理用のサインインまで行う")
    for opt, text in (("granted-at", "付与の日時"), ("expires-at", "付与の有効期限")):
        p["add-api-key"].add_argument(f"--{opt}", help=f"{text}（ISO 8601。時間帯を省けば利用者の時間帯）")
    for sub_name in ("add-api-key", "api-key-admin"):
        p[sub_name].add_argument("--org", help="組織の名前（同じ組織のキーは同じ名前にし、サインインを使い回す。省けばキーの名前）")
        p[sub_name].add_argument(
            "--admin-key", action="store_true", help="ant でサインインせず、標準入力の 1 行で Admin API キーを渡す（API キーの値の次の行）"
        )
        p[sub_name].add_argument("--install-ant", action="store_true", help="ant CLI が無ければ入れる（利用者の同意）")
    p["api-key-admin"].add_argument("name", help="API キーの名前")
    p["api-key-grant"].add_argument("name", help="API キーの名前")
    p["api-key-grant"].add_argument("usd", help="付与の額（ドル）")
    p["api-key-grant"].add_argument("granted_at", help="付与の日時（ISO 8601。時間帯を省けば利用者の時間帯）")
    p["api-key-grant"].add_argument("expires_at", help="付与の有効期限（同じ形）")
    p["api-key-monthly"].add_argument("name", help="API キーの名前")
    p["api-key-monthly"].add_argument("usd", help="月の額（ドル。0 で外す）")
    p["api-key-use"].add_argument("mode", nargs="?", choices=account_registry.USES, help="使い方（省けば今の値を出す）")
    p["api-key-use"].add_argument("--weekly-at", help="閾値（百分率。1〜100）")
    p["capacity"].add_argument("name", help="アカウントの名前")
    p["capacity"].add_argument("five", help="5 時間のクォータ（USD か -）")
    p["capacity"].add_argument("seven", help="週のクォータ（USD か -）")
    p["to-file"].add_argument("name", help="アカウントの名前")
    p["to-file"].add_argument(
        "--yes", action="store_true", help="守りが Keychain より弱くなることを了承して移す（省けば説明を出して止まる）"
    )
    p["remove"].add_argument("target", help="アカウントの名前・metered・API キーの名前")
    p["check"].add_argument("target", help="metered か API キーの名前")
