"""`ndf run` が AI を 1 回起動するたびに選ぶ起動先のアカウント（#5857）。

起動したときの環境のアカウントに固定せず、起動ごとに中継のアカウントの登録簿から選び直す。途中で中継が会話のアカウントを替えても、
次の起動から登録簿の今の値（使用率の取得の記録・外した間・再登録が必要か）で選ぶ。選び方は中継と同じ `account_decide.choose` の
`start`（並びの先頭）で、呼び出しごとに起動し直すので、呼び出しの間で替えても費用はほぼ無い。見込みの量は小さい呼び出しの分
（`relay.launch-need` の call）で、残りの少ないアカウントを使い切る（#5933）。明示の名前（`ndf run --account`・
中継の指定 `ndf relay account use`）を先に置く。

選んだアカウントは、設定のディレクトリ（`CLAUDE_CONFIG_DIR`）を含む値を子の環境へ明示して渡す（tmux のサーバーを起動した時点の
環境に頼らない）。起動の前の確かめ（使用の届け・認証の上書き）と、利用上限での替え先での実行し直しは中継の仕組み（`plan_claude`）が当てる。
登録簿にアカウントが無ければ（中継の外）選ばず、今までどおり起動したときの環境で起動する。
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional, Sequence, Union

from ndf import identity
from ndf.domains.relay import account_choice, account_decide, account_dir, account_lease, accounts, launch_target, session_env
from ndf.domains.relay import account_registry as reg
from ndf.domains.run import stops

NOT_READY_LINE = "アカウント {name} で起動できない（{why}）。設定のディレクトリ {config} でログインを確かめる"
LIMIT_LINE = "アカウント {name} が利用上限に当たり、替え先が無い。上限が戻るのは {at}。その後に同じコマンドを実行すれば続きから進む"
UNKNOWN_RESET = "分からない時刻"
REFUSED_LINE = "起動できるアカウントが無い。上限でないアカウントが起動の前の確かめで外れた: {refused}"


class Chosen(NamedTuple):
    """選んだ起動先。`env` は子の環境へ重ねる値（None の名前は外す）。"""

    name: str
    env: dict[str, Optional[str]]


class Unusable(NamedTuple):
    """起動できるアカウントが無い。`line` は停止理由の 1 行、`note` は止まりの記録の種類と値（`stops`。#5875）。"""

    line: str
    note: dict[str, Any]


def pick_account(environ: Mapping[str, str], cwd: Path, argv: Sequence[str], wanted: Optional[str]) -> Union[Chosen, Unusable, None]:
    """今使うアカウント。`environ` は子へ渡す前の環境、`wanted` は明示の名前。

    登録簿にアカウントが無い・起動できる候補が無ければ None（起動したときの環境のまま）。明示の名前で起動できなければ、
    見ている設定のディレクトリを添えた `Unusable`（`login_missing`）。上限のアカウントのほかに候補が無ければ、上限が最も早く戻る
    アカウントの戻る時刻を添えた `Unusable`（`usage_limit`。既定のログインへ落とさない）。上限でないアカウントが起動の前の確かめ
    （`account_dir.ready`）で外れて候補が無ければ、外れたアカウントの名前と理由を並べた `Unusable`（`login_missing`。#5913）。
    `CLAUDE_CONFIG_DIR` が登録済みアカウントの設定ディレクトリを指す環境でも、共有の登録簿から選ぶ（`account_registry.with_shared`）。
    """
    environ = reg.with_shared(environ)
    store = reg.store_dir(environ)
    if not reg.names(store):
        return None
    state, now = identity.load().state_dir, time.time()
    reasons = account_choice.ready_reasons(environ, store, state, now, cwd, list(argv))
    names = [n for n, why in reasons.items() if why is None]
    if wanted is not None and wanted not in names:
        return _not_ready(environ, store, wanted, cwd, argv, now)
    loaded = account_choice.loaded(store)
    rows, _ = accounts.usage_rows(store, now, {n: a.generation for n, a in loaded.items()})
    pinned = _pin_of(state)
    pool = account_decide.Pool(names, explicit=tuple(n for n in (wanted, pinned) if n), busy=account_choice.busy(store, names))
    pick = account_decide.choose("start", None, rows, pool, account_choice.need(account_lease.CALL))
    if pick.account is None or pick.account not in names:
        limited = [r.name for r in rows if r.limited and r.name in loaded]
        refused = {n: why for n, why in reasons.items() if why is not None and n not in limited}
        if refused:
            line = REFUSED_LINE.format(refused="、".join(f"{n}（{launch_target.why_of(w, n)}）" for n, w in refused.items()))
            return Unusable(line, stops.login_note(store.absolute()))
        return min((_reset_line(store, loaded[n], now) for n in limited), default=(0.0, None), key=lambda got: got[0])[1]
    return Chosen(pick.account, _overlay(environ, store, state, loaded[pick.account], cwd, argv))


def _pin_of(state: Path) -> Optional[str]:
    try:
        return accounts.pinned(state)
    except accounts.AccountError:  # noqa: NDF401 ファイル: 壊れた指定は明示に使わない（中継が理由を出して止める）
        return None


def _overlay(
    environ: Mapping[str, str], store: Path, state: Path, account: reg.Account, cwd: Path, argv: Sequence[str]
) -> dict[str, Optional[str]]:
    """登録済みアカウント `account` の子の環境のうち、起動先を決める変数（`session_env.ACCOUNT_TARGET`）の値。"""
    child = session_env.child_env(environ, state, account.name, decided=True)
    target = account_choice.launch_of(child, store, state, account, cwd, argv).env
    return {n: target.get(n) for n in session_env.ACCOUNT_TARGET}


def _not_ready(environ: Mapping[str, str], store: Path, name: str, cwd: Path, argv: Sequence[str], now: float) -> Unusable:
    config = reg.account_dir(store, name).absolute()
    if name not in reg.names(store):
        why = launch_target.why_of("not_registered", name)
    else:
        state = identity.load().state_dir
        child = session_env.child_env(environ, state, None, decided=True)
        acc = account_choice.registered(store, now, environ).get(name)
        code = (
            None
            if acc is None
            else account_dir.ready(store, name, environ, account_choice.launch_of(child, store, state, acc, cwd, argv)).reason
        )
        why = launch_target.why_of(code, name) if code else "再登録が必要か、外した間"
    return Unusable(NOT_READY_LINE.format(name=name, why=why, config=config), stops.login_note(config))


def limited(environ: Mapping[str, str], name: str) -> Unusable:
    """アカウント `name` が上限に当たり替え先が無いときの、上限が戻る時刻を添えた停止理由。"""
    store = reg.store_dir(reg.with_shared(environ))
    acc = account_choice.loaded(store).get(name)
    if acc is None:
        return Unusable(LIMIT_LINE.format(name=name, at=UNKNOWN_RESET), stops.limit_note(None))
    return _reset_line(store, acc, time.time())[1]


def _reset_line(store: Path, account: reg.Account, now: float) -> tuple[float, Unusable]:
    """上限が戻る時刻（分からなければ無限大）と、それを添えた停止理由。"""
    at = accounts.resets_at(store, account.name, account.generation, now)
    when = None if at is None else datetime.fromtimestamp(at).astimezone().isoformat(timespec="minutes")
    line = LIMIT_LINE.format(name=account.name, at=when or UNKNOWN_RESET)
    return (float("inf") if at is None else at), Unusable(line, stops.limit_note(when))
