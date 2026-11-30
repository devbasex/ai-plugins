"""見守りプロセス（`ndf lanes keep`。#4304）が耐久ワークフローを起動し直す環境。判断は `keep_decide` が持つ。

`ndf lanes start` の環境のうち、認証と設定の保存先と接続先とモデルを指す秘密でない値だけを `start.json` に残し、サブコマンドが
見守りプロセスを起動し直すときは、呼び出し元の環境からアカウントの値を取り除いて残した値を入れる。呼び出し元はレーンの
ことがあり、残すとレーンのアカウントを引き継ぐ。秘密の値は残せないので、計画を始めた環境が使う秘密の変数は名前だけを残す。
秘密でないと分かる値だけを残すので、環境変数の表に無い名前を持つ従量の接続の設定と、URL に userinfo（`user:pass@`）かクエリ
（`?` の後ろ）を持つ値も、秘密として扱う。

変数の名前はここに書かず、環境変数の表（`contracts/domains/env.json`）の列 `keeper`・`secret`・`provider`・`cloud`・
`child`・`area` で行を引く（#4304 の決定 14）。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import facts, limits
from ndf.contracts.provider_flag import declared_pairs, metered_checked, provider_on
from ndf.progress.plan import keep_decide
from ndf.values import URL_USERINFO

# 計画の記録の保存先（`run.record_dir`）の中の、起動し直しに使う値のファイル
START_FILE = "start.json"
LIMITS = "parallel-run.keep"
# 中継とレーンの 1 回の起動だけに意味がある変数の区分（名前が NDF_ の行）
_SESSION_AREAS = ("relay", "organizer")
# クエリを持つ URL。引数の名前では、キーを載せているかを言い切れないので、名前を問わない
_URL_QUERY = re.compile(r"://[^\s?]*\?")


def policy() -> keep_decide.Policy:
    """起動し直しの間隔と上限。"""
    return keep_decide.Policy(
        seconds=limits.seconds(LIMITS),
        max_seconds=limits.value(LIMITS, "max_seconds"),
        attempts=int(limits.value(LIMITS, "attempts")),
        stable_seconds=limits.value(LIMITS, "stable_seconds"),
    )


def _names(**where: Any) -> set[str]:
    return set(facts.ids("env", **where))


def _fallback() -> set[str]:
    """従量の接続の設定を値に持つ変数（列 `keeper` が drop の秘密の行）。値の中身で残すかを決める。"""
    return _names(keeper="drop", secret=True)


def _url_holds_secret(value: str) -> bool:
    """値の中の URL が資格情報を持ちうるか（userinfo かクエリがある）。"""
    return bool(URL_USERINFO.search(value) or _URL_QUERY.search(value))


def _holds_secret(value: str) -> bool:
    """従量の接続の設定が秘密を持ちうるか。

    持たないと言えるのは、全部の名前が環境変数の表の秘密でない行にあり、どの値の URL にも userinfo とクエリが無いときだけである。
    読めない値は、持つとして扱う。
    """
    got = declared_pairs(value)
    return got is None or not set(got) <= _names(secret=False) or any(_url_holds_secret(v) for v in got.values())


def _direct_clouds(environ: Mapping[str, str]) -> set[Optional[str]]:
    """`environ` が直接選んでいる提供元のクラウド（列 `cloud`）。値を解けない選択は、選んでいるとして扱う。"""
    return {r.get("cloud") for r in facts.rows("env", provider=True) if provider_on(environ.get(str(r["id"]))) is not False}


def _clouds(environ: Mapping[str, str]) -> set[Optional[str]]:
    """`environ` と、その中の読める従量の接続の設定が選んでいる提供元のクラウド。

    従量の接続の子は親の環境の認証のキーを使うので、設定の中の選択も、キーを数える判定と除く判定に含める。
    """
    declared = (declared_pairs(environ[name]) for name in _fallback() if name in environ)
    return _direct_clouds(environ).union(*(_direct_clouds(d) for d in declared if d is not None))


def _saved_names() -> set[str]:
    """値を残す候補の変数（保存先とアカウントとモデルの変数と、従量の接続で比べる秘密でない変数）。"""
    return _names(keeper="keep", secret=False) | (set(metered_checked()) - _names(secret=True))


def counted_secrets(environ: Mapping[str, str]) -> list[str]:
    """計画を始めた環境で、選んでいる提供元と認証の方式が使う秘密の変数の名前を返す。

    環境に値が真の提供元の選択が無ければ、提供元を使わない認証を数える（値を解けない選択では、Claude Code がこの認証を使いうる）。
    環境か従量の接続の設定が AWS と Foundry を選んでいれば、その認証とキーも数える。
    LLM ゲートウェイの認証とヘッダーは提供元によらず数える。値が空の変数は数えない（devcontainer などはホストで未設定の変数を
    空で定義する）。値を残す候補の変数でも、URL に userinfo かクエリがあれば秘密として数える。
    """
    clouds = _clouds(environ)
    groups = {"auth-any", "header"}
    if not any(provider_on(environ.get(name)) is True for name in facts.ids("env", provider=True)):
        groups.add("auth")
    if "aws" in clouds:
        groups |= {"aws", "aws-key"}
    if "foundry" in clouds:
        groups.add("foundry")
    used = {str(r["id"]) for r in facts.rows("env", secret=True) if r.get("keeper") in groups}
    used |= {name for name in _fallback() if name in environ and _holds_secret(environ[name])}
    used |= {name for name in _saved_names() & set(environ) if _url_holds_secret(environ[name])}
    return [n for n in facts.ids("env") if n in used and environ.get(n)]


def save_start(record: Path, cwd: Path, environ: Mapping[str, str]) -> None:
    """作業場所・残す変数の値・数えた秘密の変数の名前を `start.json`（権限 0600）へ書く。書けなければ `OSError`。"""
    counted = counted_secrets(environ)
    kept = (_saved_names() | _fallback()) - set(counted)
    body = {"cwd": str(cwd), "env": {k: v for k, v in environ.items() if k in kept}, "counted": counted}
    record.mkdir(parents=True, exist_ok=True)
    # 一時ファイルは 0600 で作られる。置き換えるまで、読み手は前の中身を読む
    handle, temp = tempfile.mkstemp(prefix=f".{START_FILE}.", dir=record)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(body, out, ensure_ascii=False)
        os.replace(temp, record / START_FILE)
    finally:
        Path(temp).unlink(missing_ok=True)


def read_start(record: Path) -> Optional[dict[str, Any]]:
    """`start.json` の中身。無い・読めない・形が違えば None（起動し直せない計画として扱う）。"""
    try:
        got = json.loads((record / START_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない記録からは起動し直さず、呼び出し元が警告する
        return None
    if not isinstance(got, dict) or not isinstance(got.get("cwd"), str):
        return None
    env, counted = got.get("env"), got.get("counted")
    if not isinstance(env, dict) or not all(isinstance(v, str) for v in env.values()):
        return None
    if not isinstance(counted, list) or not all(isinstance(n, str) for n in counted):
        return None
    return got


def restart_env(caller: Mapping[str, str], saved: Mapping[str, Any]) -> dict[str, str]:
    """起動し直しの環境。呼び出し元から中継とセッションの変数とアカウントの変数を除き、計画を始めた時の値を入れる。

    AWS のアクセスキーはアプリを利用者へ届ける操作などにも使うので、計画を始めた環境と呼び出し元のどちらかが（従量の接続の設定を
    含めて）AWS を使う提供元を選んでいるときだけ除く。
    """
    rows = facts.rows("env")
    drop = {str(r["id"]) for r in rows if r.get("area") in _SESSION_AREAS and str(r["id"]).startswith("NDF_")}
    drop |= {str(r["id"]) for r in rows if "child" in r}  # 子への渡し方を持つ行は、セッションかアカウントの変数
    drop |= _names(keeper="keep") | _names(keeper="drop") | set(metered_checked())
    if "aws" not in _clouds(caller) | _clouds(saved["env"]):
        drop -= _names(keeper="aws-key")
    return {**{k: v for k, v in caller.items() if k not in drop}, **saved["env"]}
