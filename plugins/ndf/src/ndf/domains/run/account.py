"""`ndf run` が AI を 1 回起動するたびに選ぶ起動先のアカウント（#5857）。

起動したときの環境のアカウントに固定せず、起動ごとに中継のアカウントの登録簿から選び直す。途中で中継が会話のアカウントを替えても、
次の起動から登録簿の今の値（使用率の取得の記録・外した間・再登録が必要か）で選ぶ。選び方は中継と同じ `account_decide.choose` の
`start`（並びの先頭）で、呼び出しごとに起動し直すので、呼び出しの間で替えても費用はほぼ無い。見込みの量は小さい呼び出しの分
（`relay.launch-need` の call）で、残りの少ないアカウントを使い切る（#5933）。明示の名前（`ndf run --account`・
中継の指定 `ndf relay account use`）を先に置く。

選んだアカウントは、設定のディレクトリ（`CLAUDE_CONFIG_DIR`）を含む値を子の環境へ明示して渡す（tmux のサーバーを起動した時点の
環境に頼らない）。起動の前の確かめ（使用の届け・認証の上書き）と、利用上限での替え先での実行し直しは中継の仕組み（`plan_claude`）が当てる。
登録簿にアカウントが無ければ（中継の外）選ばず、今までどおり起動したときの環境で起動する。

登録簿の API キーも、付与の残りを数えられれば同じ並びに入れる（`account_budget`。#5935）。付与の有効期限を 7 日の窓のリセットの代わりに置き、
見込みの費用が残りに入らないキーは選ばない。残りを数えられないキーは、起動できるアカウントが無いときの復帰先にする。
"""

from __future__ import annotations

import sys
import time
from datetime import datetime
from pathlib import Path
from typing import AbstractSet, Any, Mapping, NamedTuple, Optional, Sequence, Union

from ndf import identity
from ndf.adapters import claude
from ndf.domains.relay import (
    account_budget,
    account_choice,
    account_decide,
    account_dir,
    account_lease,
    accounts,
    launch_target,
    session_env,
)
from ndf.domains.relay import account_registry as reg
from ndf.domains.run import stops

NOT_READY_LINE = "アカウント {name} で起動できない（{why}）。設定のディレクトリ {config} でログインを確かめる"
LIMIT_LINE = "アカウント {name} が利用上限に当たり、替え先が無い。上限が戻るのは {at}。その後に同じコマンドを実行すれば続きから進む"
UNKNOWN_RESET = "分からない時刻"
REFUSED_LINE = "起動できるアカウントが無い。上限でないアカウントが起動の前の確かめで外れた: {refused}"
SKIPPED_LINE = "アカウント {name} を使わない（{why}）。ほかのアカウントを選び直す"


class Chosen(NamedTuple):
    """選んだ起動先。`env` は子の環境へ重ねる値（None の名前は外す）。"""

    name: str
    env: dict[str, Optional[str]]

    @property
    def key(self) -> Optional[str]:
        """登録簿の API キーなら、その名前。"""
        return self.name.removeprefix(account_decide.KEY_PREFIX) if account_decide.metered(self.name) else None


class Unusable(NamedTuple):
    """起動できるアカウントが無い。`line` は停止理由の 1 行、`note` は止まりの記録の種類と値（`stops`。#5875）。"""

    line: str
    note: dict[str, Any]


def pick_account(
    environ: Mapping[str, str], cwd: Path, argv: Sequence[str], wanted: Optional[str], skip: AbstractSet[str] = frozenset()
) -> Union[Chosen, Unusable, None]:
    """今使うアカウント。`environ` は子へ渡す前の環境、`wanted` は明示の名前、`skip` はこの呼び出しで使えなかった起動先。

    登録簿にアカウントが無い・起動できる候補が無ければ None（起動したときの環境のまま）。明示の名前で起動できなければ、
    見ている設定のディレクトリを添えた `Unusable`（`login_missing`）。上限のアカウントのほかに候補が無ければ、上限が最も早く戻る
    アカウントの戻る時刻を添えた `Unusable`（`usage_limit`。既定のログインへ落とさない）。上限でないアカウントが起動の前の確かめ
    （`account_dir.ready`）で外れて候補が無ければ、外れたアカウントの名前と理由を並べた `Unusable`（`login_missing`。#5913）。
    `CLAUDE_CONFIG_DIR` が登録済みアカウントの設定ディレクトリを指す環境でも、共有の登録簿から選ぶ（`account_registry.with_shared`）。

    選んだ登録済みアカウントは、共有の項目への symlink を付け替えて `projects` に書けるかを確かめる（`account_dir.relink`。#6383）。
    使えなければ名前と理由を標準エラーの 1 行で出し、そのアカウントを外して選び直す。
    """
    environ = reg.with_shared(environ)
    store = reg.store_dir(environ)
    if not reg.names(store):
        return None
    left_out: dict[str, Optional[str]] = dict.fromkeys(skip)  # 外す名前と、付け替えても使えなかった理由の符号
    while True:
        got = _choose_once(environ, cwd, argv, wanted, left_out)
        if not isinstance(got, Chosen) or got.key:
            return got
        code = account_dir.relink(store, got.name, environ)
        if code is None:
            return got
        why = launch_target.why_of(code, got.name)
        if got.name == wanted:
            config = reg.account_dir(store, wanted).absolute()
            return Unusable(NOT_READY_LINE.format(name=wanted, why=why, config=config), stops.login_note(config))
        left_out[got.name] = code
        print(SKIPPED_LINE.format(name=got.name, why=why), file=sys.stderr)


def _choose_once(
    environ: Mapping[str, str], cwd: Path, argv: Sequence[str], wanted: Optional[str], left_out: Mapping[str, Optional[str]]
) -> Union[Chosen, Unusable, None]:
    """`pick_account` の 1 回の選び。`left_out` の名前は選ばず、理由の符号のある名前は起動の前の確かめに外れたものとして扱う。"""
    store = reg.store_dir(environ)
    state, now = identity.load().state_dir, time.time()
    reasons, names = _launchable(account_choice.ready_reasons(environ, store, state, now, cwd, list(argv)), left_out)
    skip = frozenset(left_out)
    if wanted is not None and wanted not in names:
        return _not_ready(environ, store, wanted, cwd, argv, now)
    loaded = account_choice.loaded(store)
    rows, _ = accounts.usage_rows(store, now, {n: a.generation for n, a in loaded.items()})
    keys, spare = _api_keys(environ, store, cwd, argv, skip) if wanted is None else ([], [])
    rows += [b.usage() for b in keys]
    names += [b.usage().name for b in keys]
    picked = _first_choice(store, rows, names, (wanted, _pin_of(state)))
    if picked is None and spare:
        return _key_chosen(environ, store, state, spare[0])
    if picked not in names:
        return _none_left(store, loaded, rows, reasons, now)
    if account_decide.metered(picked):
        return _key_chosen(environ, store, state, picked)
    return Chosen(picked, _overlay(environ, store, state, loaded[picked], cwd, argv))


def _launchable(found: Mapping[str, Any], left_out: Mapping[str, Optional[str]]) -> tuple[dict[str, Any], list[str]]:
    """起動の前の確かめの理由 `found` に `left_out` の理由を重ねた値と、そのうち理由が無く外してもいない名前。"""
    reasons = {**found, **{n: why for n, why in left_out.items() if why is not None}}
    return reasons, [n for n, why in reasons.items() if why is None and n not in left_out]


def _first_choice(
    store: Path, rows: Sequence[account_decide.Usage], names: Sequence[str], explicit: Sequence[Optional[str]]
) -> Optional[str]:
    """中継と同じ選び方での、起動先の候補 `names` の先頭。`explicit` は明示の名前（無いものは None）。選べなければ None。"""
    pool = account_decide.Pool(names, explicit=tuple(n for n in explicit if n), busy=account_choice.busy(store, names))
    return account_decide.choose("start", None, rows, pool, account_choice.need(account_lease.CALL)).account


def _none_left(
    store: Path, loaded: Mapping[str, Any], rows: Sequence[account_decide.Usage], reasons: Mapping[str, Any], now: float
) -> Optional[Unusable]:
    """起動できるアカウントが無い理由。起動の前の確かめで外れたアカウント（上限のものを除く）があればその名前と理由、
    無ければ上限が最も早く戻る時刻。どちらも無ければ None（起動したときの環境で起動する）。"""
    limited = [r.name for r in rows if r.limited and r.name in loaded]
    refused = {n: why for n, why in reasons.items() if why is not None and n not in limited}
    if refused:
        line = REFUSED_LINE.format(refused="、".join(f"{n}（{launch_target.why_of(w, n)}）" for n, w in refused.items()))
        return Unusable(line, stops.login_note(store.absolute()))
    return min((_reset_line(store, loaded[n], now) for n in limited), default=(0.0, None), key=lambda got: got[0])[1]


_told: set[str] = set()  # 出した知らせ（同じ知らせを呼び出しごとに繰り返さない）


def _api_keys(
    environ: Mapping[str, str], store: Path, cwd: Path, argv: Sequence[str], skip: AbstractSet[str]
) -> tuple[list[account_budget.Budget], list[str]]:
    """登録簿の API キーのうち、起動の前の確かめに通り、見込みの費用が付与の残りに入るものと、復帰先の起動先の名前。

    使い方が `off` のキーはどちらにも入らない。人の操作で直るキーは標準エラーの 1 行で知らせる。"""
    read = account_choice.read_before(store)
    probes = account_choice.fallbacks(read, environ, None, cwd, list(argv), frozenset(skip))
    ready = {p.name for p in probes if p.reason is None}
    if not ready:
        return [], []
    found = [b for b in account_budget.budgets(store, environ, time.time()) if b.usage().name in ready]
    for line in account_budget.notes(found):
        if line not in _told:
            _told.add(line)
            print(line, file=sys.stderr)
    return [b for b in found if b.fits], [b.usage().name for b in found if b.state in account_budget.FALLBACK]


def _key_chosen(environ: Mapping[str, str], store: Path, state: Path, target: str) -> Chosen:
    """登録簿の API キー `target`（`key:<名前>`）の起動先。"""
    name = target.removeprefix(account_decide.KEY_PREFIX)
    child = session_env.child_env(environ, state, target, decided=True)
    generation = reg.row_generation(reg.read_book(store)["keys"].get(name))
    env = account_choice.key_child_env(child, name, generation or "")  # noqa: NDF501 ファイル: 世代の無い行は起動の前の確かめで外れている
    return Chosen(target, {n: env.get(n) for n in session_env.ACCOUNT_TARGET})


def settle_key(environ: Mapping[str, str], name: str, reply: claude.ClaudeReply) -> bool:
    """API キーの呼び出しの後始末（費用の記録と、残高切れの記録）。別の起動先で実行し直してよければ真。

    費用を読めずに終わった（期限切れなど）呼び出しは見込みの費用で数える。実行し直すのは、残高切れ・上限と、費用の掛からないうちに
    失敗した（起動の前の確かめ・キーの失効など）とき。"""
    store, now = reg.store_dir(reg.with_shared(environ)), time.time()
    unread = reply.failure is claude.Failure.TIMEOUT and reply.launched and not reply.cost
    usd = account_budget.call_usd() if unread else reply.cost
    if usd:
        account_budget.spend(store, name, usd, now)
    if reply.failure is claude.Failure.CREDIT_LOW:
        account_budget.mark_spent(store, name, now)
    if reply.ok or reply.failure in (claude.Failure.TIMEOUT, claude.Failure.NO_SLOT):
        return False
    return not usd or reply.failure in (claude.Failure.CREDIT_LOW, claude.Failure.USAGE_LIMIT)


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
